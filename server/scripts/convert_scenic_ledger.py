"""广西 A 级景区台账（文旅厅官方导出，WGS84 坐标）→ pois 导入 CSV。

输入：用户提供的《广西A级景区台账_全量.txt》（688 条，官方导出，可信度 A）。
输出：server/data/pois/pois_gx_ledger.csv，供 scripts/import_pois.py 导入。

为什么必须转坐标系
------------------
台账坐标是 WGS84（天地图 CGCS2000），而项目全部路径计算走高德 API
（`integrations/amap.py`），高德要求 GCJ-02。不转换的话每个点会偏
100–600 米——对驾车 60km 无感，但步行段（校验器按步行速度重算时间链）
会整体失真。转换算法是公开的标准纠偏公式，不可逆、误差 <1m。

字段映射
--------
- amap_id：台账没有高德 ID。生成稳定合成 ID `gxled_<md5(城市+区县+名)[:12]>`，
  幂等导入按它 upsert；后续可用 geocode_pois.py 反查真实高德 ID 替换。
- category：全部为 scenic（这份台账只含景区；餐饮 POI 走 import_food_pois.py）。
- theme：台账「类别」与模型 theme 枚举完全同源（自然山水/历史人文/主题乐园/
  红色/工业/乡村/其他），直接映射；意外值降级为「其他」。
- 开放时间/票价：官方库未提供（备注列写明），留空——不编造（§6.4 纪律），
  由 facts 台账后续补。
"""
from __future__ import annotations

import csv
import hashlib
import math
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

HEADER = ["城市", "区县", "景点名", "级别", "类别", "地址", "经度", "纬度"]
THEMES = {"自然山水", "历史人文", "主题乐园", "红色", "工业", "乡村", "其他"}
LEVELS = {"5A", "4A", "3A", "2A"}

#: 台账文件默认路径（微信接收目录）；也可 --src 指定
DEFAULT_SRC = Path(
    r"C:\Users\Nanxi_New\Documents\xwechat_files\wxid_doa1u2p90s7522_85e6"
    r"\msg\file\2026-11\广西A级景区台账_全量.txt"
)
OUT = Path(__file__).resolve().parents[1] / "data" / "pois" / "pois_gx_ledger.csv"


def wgs84_to_gcj02(lat: float, lng: float) -> tuple[float, float]:
    """WGS84 → GCJ-02 标准纠偏（火星坐标系）。中国大陆境内适用。"""
    if 72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271:
        pass
    else:
        return lat, lng  # 境外/异常：原样返回
    a = 6378245.0
    ee = 0.00669342162296594323

    def _t_lat(x: float, y: float) -> float:
        ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
        ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
        ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
        ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
        return ret

    def _t_lng(x: float, y: float) -> float:
        ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
        ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
        ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
        ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
        return ret

    d_lat = _t_lat(lng - 105.0, lat - 35.0)
    d_lng = _t_lng(lng - 105.0, lat - 35.0)
    rad_lat = lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1 - ee * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / ((a * (1 - ee)) / (magic * sqrt_magic) * math.pi)
    d_lng = (d_lng * 180.0) / (a / sqrt_magic * math.cos(rad_lat) * math.pi)
    return lat + d_lat, lng + d_lng


def parse_rows(src: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """解析台账 txt。

    不能用 csv.DictReader：地址列含未转义逗号（如「德峨镇三冲村,111.005555」），
    按列硬切会错位出假行。改为行级解析：
    1. 整行按逗号切；
    2. 找到相邻两个「数值且在广西范围」的字段 → 经度,纬度（地址碎片里
       不会出现两个相邻浮点数，电话/日期/URL 也都不是广西范围内的浮点）；
    3. 前 5 个字段 = 城市/区县/景点名/级别/类别，中间 = 地址，后面 = 其余列。

    返回 (有坐标的行, 缺坐标的行)。缺坐标的行**完整保留字段**——它们可由
    scripts/geocode_missing_ledger.py 走高德反查坐标后入库，不直接丢弃。
    """
    rows: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []
    with src.open(encoding="utf-8-sig") as fh:
        lines = fh.read().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("城市,区县"))
    for raw in lines[start + 1:]:
        if not raw or raw.startswith("#") or raw.startswith("===") or raw.startswith("合计"):
            continue
        f = raw.split(",")
        if len(f) < 3:
            continue
        coords: tuple[int, int] | None = None
        for i in range(5, len(f) - 1):
            try:
                lng, lat = float(f[i]), float(f[i + 1])
            except ValueError:
                continue
            if 104.0 <= lng <= 113.0 and 20.0 <= lat <= 27.0:
                coords = (i, i + 1)
                break
        name = unicodedata.normalize("NFKC", f[2] if len(f) > 2 else "").strip()
        city = (f[0] if f else "").strip()
        if not name or not city.endswith("市"):
            continue
        rec = {
            "城市": city,
            "区县": (f[1] or "").strip(),
            "景点名": name,
            "级别": (f[3] or "").strip(),
            "类别": (f[4] or "").strip(),
        }
        if coords is None:
            missing.append(rec)
            continue
        i, j = coords
        rec["地址"] = ",".join(f[5:i]).strip()
        rec["经度"] = f[i]
        rec["纬度"] = f[j]
        rows.append(rec)
    return rows, missing


def to_import_rows(rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[str]]:
    out: list[dict[str, str]] = []
    errors: list[str] = []
    for r in rows:
        name = unicodedata.normalize("NFKC", r.get("景点名") or "").strip()
        city = (r.get("城市") or "").strip()
        district = (r.get("区县") or "").strip()
        try:
            lat_w = float(r["纬度"])
            lng_w = float(r["经度"])
        except (KeyError, TypeError, ValueError):
            errors.append(f"{city}/{district}/{name}: 经纬度非法 {r.get('经度')},{r.get('纬度')}")
            continue
        if not (20.0 <= lat_w <= 27.0 and 104.0 <= lng_w <= 113.0):
            errors.append(f"{name}: 坐标不在广西范围 {lat_w},{lng_w}")
            continue
        lat, lng = wgs84_to_gcj02(lat_w, lng_w)
        level = (r.get("级别") or "").strip()
        if level not in LEVELS:
            errors.append(f"{name}: 未知级别 {level!r}")
            continue
        theme = (r.get("类别") or "").strip()
        if theme not in THEMES:
            theme = "其他"
        seed = hashlib.md5(f"{city}|{district}|{name}".encode()).hexdigest()[:12]
        out.append({
            "amap_id": f"gxled_{seed}",
            "name_zh": name,
            "category": "scenic",
            "lat": f"{lat:.6f}",
            "lng": f"{lng:.6f}",
            "address_zh": (r.get("地址") or "").strip() or "",
            "status": "active",
            "city": city,
            "district": district,
            "level": level,
            "theme": theme,
        })
    return out, errors


def main() -> int:
    src = Path(sys.argv[sys.argv.index("--src") + 1]) if "--src" in sys.argv else DEFAULT_SRC
    if not src.is_file():
        raise SystemExit(f"台账不存在: {src}")
    rows, missing = parse_rows(src)
    print(f"[convert] 解析到 {len(rows)} 条；缺坐标 {len(missing)} 条"
          f"（由 scripts/geocode_missing_ledger.py 高德反查）")
    for r in missing:
        print("  ·", r["城市"], r["景点名"])
    out, errors = to_import_rows(rows)
    if errors:
        print("[convert] 异常行：", file=sys.stderr)
        for e in errors:
            print("  -", e, file=sys.stderr)
        if len(errors) > len(rows) // 10:
            raise SystemExit("异常比例过高，中止")
    with OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    # 纠偏量抽样验证：GCJ-02 相对 WGS84 的偏移应在 ~0.001–0.006 度
    sample = out[0]
    print(f"[convert] 抽样: {sample['name_zh'][:12]}… {sample['lat']},{sample['lng']}")
    print(f"[convert] 写出 {len(out)} 条 → {OUT}")


if __name__ == "__main__":
    main()
