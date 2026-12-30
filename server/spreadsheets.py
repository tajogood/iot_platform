"""Administrator XLSX import using the same registration transaction as single sensors."""
from io import BytesIO
from zipfile import ZipFile

import openpyxl
import xlsxwriter
from fastapi import Depends, HTTPException, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from contracts import Sensor
from server.ingest import connect
from server.registry import admin, issue_sensor_key, manage, record

HEAD = ("센서 ID", "이름", "수집 방식", "단위", "주기(초)", "게이트웨이 ID", "주소", "배율", "MQTT 토픽", "값 경로")
EXAMPLES = [
    ("farm.a.env.temp", "A 온도", "direct", "degC", 60, "", "", "", "", "value"),
    ("farm.b.env.temp", "B 온도", "push", "degC", 30, "gw-02"),
    ("farm.c.env.temp", "C 온도", "mqtt", "degC", 60, "", "", "", "field/c/temp", "data.temp"),
    ("farm.d.env.temp", "D 온도", "modbus", "degC", 60, "gw-01", 100, 0.1),
]


@manage.get("/sensors/excel/template")
def template():
    buf = BytesIO()
    with xlsxwriter.Workbook(buf, {"in_memory": True}) as book:
        style = book.add_format({"bold": True, "bg_color": "#10665D", "font_color": "white"})
        for title in ("센서 등록", "예시"):
            sheet = book.add_worksheet(title)
            sheet.freeze_panes(1, 0)
            sheet.set_column(0, 9, 22)
            sheet.set_row(0, 26)
            sheet.write_row(0, 0, HEAD, style)
            sheet.data_validation("C2:C501", {"validate":"list","source":["direct","push","mqtt","modbus","bacnet","contact"]})
        for i, example in enumerate(EXAMPLES, 1):
            sheet.write_row(i, 0, example)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=sensors.xlsx"})


def parse(raw):
    with ZipFile(BytesIO(raw)) as archive:
        files = archive.infolist()
        if len(files)>100 or sum(f.file_size for f in files)>12*1024**2 or any(
                f.filename.lower().endswith(".bin") for f in files):
            raise ValueError()
    book = openpyxl.load_workbook(BytesIO(raw), read_only=True, keep_links=False)
    try:
        if set(book.sheetnames) - {"센서 등록", "예시"}:
            raise ValueError()
        sheet = book["센서 등록"]
        sheet.reset_dimensions()
        result = []
        for i, row in enumerate(sheet.rows, 1):
            if i>501 or len(row)>len(HEAD):
                raise HTTPException(422, "등록 시트는 제목 포함 501행, 10열까지 가능합니다")
            if any(c.data_type in ("f","e") for c in row):
                raise HTTPException(422, f"{i}행에 수식이나 오류가 있습니다. 값만 입력하세요")
            values = [str(c.value).strip() if c.value is not None else "" for c in row]
            if i==1:
                if tuple(values)!=HEAD:
                    raise ValueError()
            elif any(values):
                result.append((i,values+[""]*(len(HEAD)-len(values))))
        if not result:
            raise HTTPException(422, "센서 등록 시트에 데이터를 입력하세요")
        return result
    finally:
        book.close()


def sensor(values):
    pid,name,mode,unit,period,gw,address,scale,topic,path = values
    mode = mode.lower()
    if mode in ("direct","mqtt","push"):
        if address or scale or (mode=="push" and (not gw or gw.startswith("_") or path)) or (mode!="push" and gw):
            raise ValueError("푸시는 주소·배율을 비우고 push 방식만 게이트웨이 ID를 입력하세요. push는 값 경로를 비우세요")
        gw = {"direct":"_direct","mqtt":"_mqtt"}.get(mode,gw)
        mode,address = "push",0
    elif mode not in ("modbus","bacnet","contact") or path:
        raise ValueError("수집 방식과 값 경로를 확인하세요")
    return Sensor(point_id=pid,name=name,source=mode,unit=unit,interval_s=period,
                  gateway_id=gw or "gw-01",address=address,scale=scale or 1,topic=topic,value_path=path or "value")


def process(raw, actor, commit, response):
    try:
        rows = parse(raw)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "엑셀 양식과 시트 이름을 확인하세요") from exc
    errors, sensors, keys = [], [], {}
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(317001)")
        for i,values in rows:
            try:
                spec = sensor(values)
                with db.transaction():
                    record(db,spec,"registered",actor,"엑셀 등록",True)
                sensors.append(spec)
            except ValidationError as exc:
                fields = dict(zip(("point_id","name","source","unit","interval_s","gateway_id","address","scale","topic","value_path"),HEAD))
                labels = [fields.get(e["loc"][0],"입력값") if e["loc"] else "통신 설정" for e in exc.errors()]
                errors.append(f"{i}행 · {', '.join(labels)} 확인 필요")
            except (HTTPException,ValueError) as exc:
                errors.append(f"{i}행 · {getattr(exc,'detail',str(exc))}")
        if errors or not commit:
            db.rollback()
        else:
            for spec in sensors:
                if spec.gateway_id=="_direct":
                    keys[spec.point_id] = issue_sensor_key(db,spec.point_id,response)
    return dict(count=len(rows),errors=errors,keys=keys,registered=commit and not errors)


@manage.post("/sensors/excel/import")
async def upload(request:Request,response:Response,commit:bool=False,actor=Depends(admin)):
    data = bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk)>2*1024**2:
            raise HTTPException(413,"파일 크기는 2MB까지 가능합니다")
        data.extend(chunk)
    return await run_in_threadpool(process,data,actor,commit,response)
