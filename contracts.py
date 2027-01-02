"""The only sensor settings accepted by the demo gateway. No host or command fields."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from gateway.registers import ByteOrder, DataType, width
from transport import POINT, CONTACT, ENERGY, TEMP

BUILTINS = {
    POINT: ("냉난방 순시 전력", "modbus", 0, "kW", 1, 0.01),
    CONTACT: ("누수 접점", "contact", 0, "bool", 1, 1),
    ENERGY: ("냉난방 누적 전력량", "counter", 1, "kWh", 60, 0.001),
    TEMP: ("전시실 온도", "bacnet", 1, "degC", 2, 1),
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Conversion(Strict):
    factor: float = Field(default=1,ge=-1000000,le=1000000)
    offset: float = Field(default=0,ge=-1e12,le=1e12)
    operation: Literal["value","add","subtract","multiply","divide"] = "value"
    operand: str = Field(default="",max_length=120)

    @model_validator(mode="after")
    def check(self):
        import re
        if self.factor==0 or (self.operation=="value")!= (not self.operand):
            raise ValueError("배율과 두 번째 경로를 확인하세요")
        if self.operand and not re.fullmatch(r"[^\s.]+(\.[^\s.]+){0,7}",self.operand):
            raise ValueError("두 번째 경로 오류")
        return self


class EdgeInput(Strict):
    data_type: DataType = "uint16"
    byte_order: ByteOrder = "big"
    link: str = Field(default="",pattern=r"^([a-z][a-z0-9_-]{0,31})?$")
    driver: Literal["modbus","bacnet","mqtt","rtu","opcua"]
    ua_tag: str = Field(default="",pattern=r"^([a-f0-9]{64})?$")
    function: Literal[3,4] = 4
    channel: int = Field(default=0, ge=0, le=65535)
    device: int = Field(default=1, ge=1, le=247)
    topic: str = Field(default="", max_length=180, pattern=r"^[a-zA-Z0-9_./-]*$")
    multiplier: float = Field(default=1,gt=0,le=1000000)


    @model_validator(mode="after")
    def check_words(self):
        if (self.driver=="opcua")!=bool(self.ua_tag) or (self.ua_tag and (self.link or self.channel or self.device!=1)):
            raise ValueError("OPC UA 태그 설정 오류")
        if self.driver in ("rtu","modbus"):
            width(self.data_type,self.byte_order,self.channel)
        elif self.data_type!="uint16" or self.byte_order!="big":
            raise ValueError("Modbus 센서만 데이터 형식을 지정할 수 있습니다")
        return self


class Sensor(Strict):
    edge: EdgeInput | None = None
    conversion: Conversion | None = None
    point_id: str = Field(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){3}$", max_length=150)
    name: str = Field(min_length=1, max_length=80)
    source: Literal["modbus","bacnet","contact","counter","push"]
    gateway_id: str = Field(default="gw-01",pattern=r"^(_direct|_mqtt|[a-z][a-z0-9_-]{1,47})$")
    topic: str = Field(default="",max_length=256)
    value_path: str = Field(default="value", max_length=120, pattern=r"^[^\s.]+(\.[^\s.]+){0,7}$")
    address: int = Field(ge=0,le=1009)
    unit: Literal["degC","kW","kWh","bool","ppm","%","ug/m3","m3","count"]
    interval_s: int = Field(default=60, ge=1, le=3600)
    scale: float = Field(default=1, gt=0, le=1000000)
    low: float | None = None
    high: float | None = None
    max_change: float | None = Field(default=None,gt=0)
    stuck_s: int | None = Field(default=None,ge=1)
    deviation: float = Field(default=0.3,gt=0)
    components: list[str] = Field(default_factory=list,max_length=100)
    tolerance: float = Field(default=0.1,ge=0)
    model: str = Field(default="",max_length=100)
    serial: str = Field(default="",max_length=100)
    location: str = Field(default="",max_length=200)
    photo_ref: str = Field(default="",max_length=300)
    installed: date | None = None
    warranty_until: date | None = None
    battery_changed: date | None = None
    calibrated: date | None = None
    next_calibration: date | None = None
    next_battery: date | None = None

    @model_validator(mode="after")
    def validate_spec(self):
        if self.edge:
            if (self.source!="push" or self.gateway_id in ("gw-01","_direct","_mqtt")
                    or (self.edge.driver=="rtu" and not self.edge.link)
                    or (self.edge.driver!="rtu" and self.edge.function!=4)
                    or (self.edge.driver=="mqtt" and self.edge.link)
                    or (self.edge.driver=="mqtt")!=bool(self.edge.topic)):
                raise ValueError("현장 게이트웨이와 수집 방식을 확인하세요")
        if self.conversion and (self.gateway_id not in ("_direct","_mqtt") or self.unit=="bool"):
            raise ValueError("숫자 JSON 센서만 변환할 수 있습니다")
        if self.low is not None and self.high is not None and self.low>=self.high:
            raise ValueError("정상 범위 오류")
        if self.gateway_id == "_mqtt":
            if not self.topic or any(c in self.topic for c in ("+", "#", "\x00")):
                raise ValueError("정확한 MQTT 토픽이 필요합니다")
        elif self.topic:
            raise ValueError("외부 MQTT 센서만 토픽을 지정할 수 있습니다")
        if self.source == "push":
            if self.gateway_id == "gw-01" or self.point_id in BUILTINS or self.scale != 1 or self.address != 0:
                raise ValueError("PUSH 센서 설정 오류")
            return self
        if self.gateway_id != "gw-01":
            raise ValueError("폴링 장비는 gw-01에 연결하세요")
        if self.point_id in BUILTINS:
            _, source, addr, unit, seconds, scale = BUILTINS[self.point_id]
            if (self.source,self.address,self.unit,self.interval_s,self.scale)!=(source,addr,unit,seconds,scale):
                raise ValueError("기본 모의 장치의 통신 설정은 고정입니다")
        elif self.source == "contact":
            if (self.address not in (1,2,3) or self.unit!="bool" or self.interval_s!=1 or self.scale!=1
                or self.point_id.split(".")[-1] != {1:"fire",2:"fire_fault",3:"door"}[self.address]):
                raise ValueError("모의 접점 번호, 단위 또는 주기 오류")
        elif self.source == "modbus":
            units = {0:"degC",1:"%",2:"ppm",3:"kW",4:"ug/m3",5:"count"}
            if not 10<=self.address<=1009 or self.unit != units[(self.address-10)%6]:
                raise ValueError("모의 레지스터 주소 또는 단위 오류")
        elif not (self.source=="bacnet" and self.address==2 and self.unit=="degC"):
            raise ValueError("지원하지 않는 모의 주소 또는 단위")
        if self.components and (self.point_id in self.components or
                len(set(self.components))!=len(self.components) or self.unit!="kW"):
            raise ValueError("전력 합계 구성 오류")
        return self

    @property
    def period(self):
        return 60 if self.source=="contact" else self.interval_s


def defaults():
    for pid,(name,source,addr,unit,seconds,scale) in BUILTINS.items():
        yield Sensor(point_id=pid,name=name,source=source,address=addr,unit=unit,
                     interval_s=seconds,scale=scale,serial=f"demo-{source}")


class Snapshot(Strict):
    revision: int = Field(ge=1)
    sensors: list[Sensor] = Field(max_length=1010)
