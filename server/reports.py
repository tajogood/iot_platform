"""KST console views and exports. Only the local summary is anonymous."""
import csv
import io
from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import HTTPException, Response
import xlsxwriter

from server.history import router
from server.ingest import connect
from server.quality import reception, interruptions, issues
from server.registry import manage
from server.rollups import KST
from transport import ENERGY, SITE


def window(start, end):
    if not 0 <= (end-start).days < 31:
        raise HTTPException(422,"시작일부터 최대 31일까지 조회할 수 있습니다")
    return (datetime.combine(start,time.min,KST),
            datetime.combine(end,time.min,KST)+timedelta(days=1))


@router.get("/overview")
def overview():
    now=datetime.now(KST)
    today=now.replace(hour=0,minute=0,second=0,microsecond=0)
    with connect() as db:
        totals=db.execute("""SELECT sum(usage_sum) kwh,sum(valid_deltas) minutes
            FROM readings_15m WHERE site_id=%s AND point_id=%s AND bucket BETWEEN %s AND %s""",
            (SITE,ENERGY,today,now)).fetchone()
        alerts=db.execute("SELECT count(*) n FROM alerts WHERE site_id=%s AND stage!='closed'",(SITE,))
        visitors=db.execute("""SELECT point_id,bucket,maximum FROM readings_1h JOIN points
            USING(site_id,point_id) WHERE site_id=%s AND bucket BETWEEN %s AND %s
            AND spec->>'unit'='count' ORDER BY bucket DESC""",(SITE,today,now)).fetchall()
        return dict(**totals,alerts=alerts.fetchone()["n"],visitors=visitors,now=now)


@router.get("/comparison")
def comparison(month:date):
    begin=datetime.combine(month.replace(day=1),time.min,KST)
    prev=begin.replace(year=begin.year-1)
    stop=(begin+timedelta(days=32)).replace(day=1)
    with connect() as db:
        power=db.execute("""SELECT point_id, to_char(bucket AT TIME ZONE 'Asia/Seoul','YYYY-MM') period,
            sum(total)/nullif(sum(n),0) kw FROM readings_1d JOIN points USING(site_id,point_id)
            WHERE site_id=%s AND bucket>=%s AND bucket<%s AND spec->>'unit'='kW'
            GROUP BY 1,2 ORDER BY 1,2""",(SITE,prev,stop)).fetchall()
        usage=db.execute("""SELECT to_char(bucket AT TIME ZONE 'Asia/Seoul','YYYY-MM') period,
            sum(usage_sum) kwh, sum(valid_deltas) minutes FROM readings_1d
            WHERE site_id=%s AND point_id=%s AND bucket>=%s AND bucket<%s
            GROUP BY 1 ORDER BY 1 DESC""",(SITE,ENERGY,prev,stop)).fetchall()
        return dict(power=power,usage=usage)


@manage.get("/quality")
def quality(start:date,end:date,group:Literal["sensor","space","device","gateway","all"]="sensor",
            interval:Literal["hour","day","month"]="month"):
    lo,hi=window(start,end)
    with connect() as db:
        limits=db.execute("SELECT normal,warning FROM quality_limits WHERE site_id=%s",(SITE,)).fetchone()
    return dict(limits=limits,rates=reception(lo,hi,group,interval),issues=issues(lo,hi),
                gaps=interruptions(lo,hi))


@manage.get("/operators")
def operators():
    with connect() as db:
        return db.execute("""SELECT actor,max(t) last_action,count(*) actions FROM (
            SELECT actor,happened_at t FROM device_history WHERE site_id=%s
            UNION ALL SELECT actor,at FROM alert_actions JOIN alerts ON alerts.id=alert_id
            WHERE site_id=%s) a GROUP BY actor ORDER BY last_action DESC""",(SITE,SITE)).fetchall()


def stamp(ts):
    return ts.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S") if ts else ""


def rows_for(kind,lo,hi):
    if kind=="reception":
        return ["월","센서","예정","적시","최종","최종 수신률 (%)","상태"],[
            [stamp(r["bucket"])[:7],r["name"],r["expected"],r["timely"],r["final"],
             round(r["final_rate"]*100,2) if r["expected"] else None,r["status"]]
            for r in reception(lo,hi,interval="month")]
    with connect() as db:
        if kind=="energy":
            rows=db.execute("""SELECT bucket,usage_sum,valid_deltas,corrected FROM readings_1d
                WHERE site_id=%s AND point_id=%s AND bucket>=%s AND bucket<%s ORDER BY bucket""",
                (SITE,ENERGY,lo,hi)).fetchall()
            lookup={stamp(r["bucket"])[:10]:r for r in rows}
            output=[]
            while lo<hi:
                day=stamp(lo)[:10]
                r=lookup.get(day) or {}
                minutes=r.get("valid_deltas",0)
                output.append([day,float(r["usage_sum"]) if minutes else None,minutes,
                    "완료" if minutes==1440 else "부분" if minutes else "자료 없음",
                    "보정" if r.get("corrected") else ""])
                lo+=timedelta(days=1)
            return ["날짜","유효 사용량 (kWh)","유효 구간 (분)","집계","보정"],output
        rows=db.execute("""SELECT * FROM alerts WHERE site_id=%s AND opened_at>=%s
            AND opened_at<%s ORDER BY opened_at DESC LIMIT 50001""",(SITE,lo,hi)).fetchall()
        if len(rows)>50000:
            raise HTTPException(422,"알림 5만 건 초과 · 기간을 줄이세요")
        stages=dict(open="발생",acknowledged="확인",acted="조치",closed="종료")
        return ["발생 (KST)","대상","알림","처리","복귀","종료"],[
            [stamp(r["opened_at"]),r["target"],r["title"],stages[r["stage"]],
             stamp(r["recovered_at"]),stamp(r["closed_at"])] for r in rows]


@manage.get("/reports/{kind}")
def report(kind:Literal["energy","alerts","reception"],start:date,end:date,
           format:Literal["json","csv","xlsx"]="json"):
    cols,rows=rows_for(kind,*window(start,end))
    if format=="json":
        return dict(columns=cols,rows=rows)
    headers={"Content-Disposition":f'attachment; filename="demo-{kind}-{start}-{end}.{format}"'}
    if format=="csv":
        buf=io.StringIO()
        writer=csv.writer(buf)
        for row in [cols,*rows]:
            writer.writerow(["'"+x if isinstance(x,str) and x.lstrip().startswith(("=","+","-","@"))
                             else x for x in row])
        return Response(buf.getvalue().encode("utf-8-sig"),media_type="text/csv",headers=headers)
    out=io.BytesIO()
    with xlsxwriter.Workbook(out,{"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False}) as book:
        sheet=book.add_worksheet("모의 자료")
        sheet.freeze_panes(1,0)
        sheet.set_column(0,len(cols)-1,26)
        sheet.set_column(1,2,45)
        sheet.write_row(0,0,cols,book.add_format({"bold":True,"font_color":"white","bg_color":"#006957"}))
        for i,row in enumerate(rows,1):
            sheet.write_row(i,0,row)
        sheet.autofilter(0,0,len(rows),len(cols)-1)
    return Response(out.getvalue(),headers=headers,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
