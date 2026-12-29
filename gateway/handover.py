"""Check the contractor's 18-column sheet. Only explicit simulator rows may be converted."""
import argparse
import csv
import math
from pathlib import Path
import re

from contracts import Sensor

HEADER="point_id,한글명,공간,설비,제조사,모델,통신방식,IP 또는 포트,장치번호,주소,자료형,바이트순서,배율,단위,정상최소,정상최대,수집주기초,비고".split(",")
FIELDS="point_id name source address unit scale interval_s low high model location".split()


def convert(path, demo=False):
    seen=set()
    result=[]
    with Path(path).open(encoding="utf-8-sig",newline="") as stream:
        rows=csv.reader(stream,strict=True)
        if next(rows,None)!=HEADER:
            raise ValueError("1행 열 이름 또는 순서를 확인하세요")
        for row in rows:
            try:
                if len(row)!=18 or not all(s.strip() for s in row[:17]):
                    raise ValueError("18개 열과 비고 외 필수값을 확인하세요")
                pid,name,room,device,maker,model,proto,host,unit_id,addr,dtype,order,scale,unit,lo,hi,period,note=(
                    value.strip() for value in row)
                if not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){3}",pid):
                    raise ValueError("포인트 ID 형식 오류")
                for key in [("id",pid),("name",name),("address",proto,host,unit_id,addr)]:
                    if key in seen:
                        raise ValueError("ID, 한글명 또는 통신 주소 중복")
                    seen.add(key)
                if not all(math.isfinite(float(x)) for x in (lo,hi,scale)) or float(lo)>=float(hi) or float(scale)<=0 or int(period)<=0:
                    raise ValueError("정상 범위, 배율 또는 주기 오류")
                if proto=="BACnet/IP":
                    if not re.fullmatch(r"[a-zA-Z-]+:[0-9]+",addr):
                        raise ValueError("BACnet 주소는 객체종류:번호 형식입니다")
                elif proto not in ("Modbus TCP","Modbus RTU","접점") or not addr.isdigit():
                    raise ValueError("통신 방식 또는 주소 오류")
                if demo:
                    source={"Modbus TCP":"modbus","BACnet/IP":"bacnet","접점":"contact"}.get(proto)
                    if host!="SIMULATOR" or not source or (source=="bacnet" and not addr.startswith("analog-value:")):
                        raise ValueError("모의 장비 전용 변환입니다")
                    sensor=Sensor(point_id=pid,name=name,location=room,model=model,source=source,
                        address=int(addr.split(":")[-1]),unit=unit,scale=float(scale),interval_s=int(period),
                        low=float(lo),high=float(hi))
                    result.append(sensor.model_dump(include=set(FIELDS)))
                else:
                    result.append(pid)
            except ValueError as exc:
                raise ValueError(f"{rows.line_num}행 {exc}") from exc
    if not result:
        raise ValueError("입력한 센서가 없습니다")
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--demo-csv")
    args=parser.parse_args()
    data=convert(args.path,bool(args.demo_csv))
    if args.demo_csv:
        with open(args.demo_csv,"x",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(data)
    print(f"{len(data)}건 확인")
