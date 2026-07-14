"""
locationCity computation for expense_data.json (schema v1.1).

New local module — NOT part of the reimbursement-helper snapshot. Provides
deterministic Chinese-city -> "Pinyin, Province" conversion for downstream
consumers that need an unambiguous location string (pinyin alone is
ambiguous: 泰州/台州 both romanize to "Taizhou").

No silent default city. Unlike core.location.extract_city's DEFAULT_CITY
fallback, every function here returns None when the city cannot be
determined — see docs/superpowers/specs/2026-07-14-expense-data-location-city-meal-type-design.md
for the rationale.
"""

from typing import Dict, Optional

from .location import CITY_CODE_MAPPING, extract_city_from_tax_id, get_llm_city

# =============================================================================
# City -> Pinyin
# =============================================================================
# Reverse of reimbursement-helper's englishToChinese table (pinyin -> Chinese),
# with duplicate-pinyin gaps filled in from CITY_CODE_MAPPING (that table can
# only hold one Chinese city per pinyin spelling, so cities whose pinyin was
# already claimed by another city were missing from the source table).

CITY_PINYIN: Dict[str, str] = {
    "北京": "Beijing", "上海": "Shanghai", "天津": "Tianjin", "重庆": "Chongqing",
    "石家庄": "Shijiazhuang", "唐山": "Tangshan", "秦皇岛": "Qinhuangdao", "邯郸": "Handan",
    "邢台": "Xingtai", "保定": "Baoding", "张家口": "Zhangjiakou", "承德": "Chengde",
    "沧州": "Cangzhou", "廊坊": "Langfang", "衡水": "Hengshui",
    "太原": "Taiyuan", "大同": "Datong", "阳泉": "Yangquan", "长治": "Changzhi",
    "晋城": "Jincheng", "朔州": "Shuozhou", "晋中": "Jinzhong", "运城": "Yuncheng",
    "忻州": "Xinzhou", "临汾": "Linfen", "吕梁": "Lvliang",
    "呼和浩特": "Hohhot", "包头": "Baotou", "乌海": "Wuhai", "赤峰": "Chifeng",
    "通辽": "Tongliao", "鄂尔多斯": "Ordos", "呼伦贝尔": "Hulunbuir", "巴彦淖尔": "Bayannur",
    "乌兰察布": "Ulanqab",
    "沈阳": "Shenyang", "大连": "Dalian", "鞍山": "Anshan", "抚顺": "Fushun",
    "本溪": "Benxi", "丹东": "Dandong", "锦州": "Jinzhou", "营口": "Yingkou",
    "阜新": "Fuxin", "辽阳": "Liaoyang", "盘锦": "Panjin", "铁岭": "Tieling",
    "朝阳": "Chaoyang", "葫芦岛": "Huludao",
    "长春": "Changchun", "吉林": "Jilin", "四平": "Siping", "辽源": "Liaoyuan",
    "通化": "Tonghua", "白山": "Baishan", "松原": "Songyuan", "白城": "Baicheng",
    "哈尔滨": "Harbin", "齐齐哈尔": "Qiqihar", "鸡西": "Jixi", "鹤岗": "Hegang",
    "双鸭山": "Shuangyashan", "大庆": "Daqing", "伊春": "Yichun", "佳木斯": "Jiamusi",
    "七台河": "Qitaihe", "牡丹江": "Mudanjiang", "黑河": "Heihe", "绥化": "Suihua",
    "大兴安岭": "Daxinganling",
    "南京": "Nanjing", "无锡": "Wuxi", "徐州": "Xuzhou", "常州": "Changzhou",
    "苏州": "Suzhou", "南通": "Nantong", "连云港": "Lianyungang", "淮安": "Huaian",
    "盐城": "Yancheng", "扬州": "Yangzhou", "镇江": "Zhenjiang", "泰州": "Taizhou",
    "宿迁": "Suqian",
    "杭州": "Hangzhou", "宁波": "Ningbo", "温州": "Wenzhou", "嘉兴": "Jiaxing",
    "湖州": "Huzhou", "绍兴": "Shaoxing", "金华": "Jinhua", "衢州": "Quzhou",
    "舟山": "Zhoushan", "台州": "Taizhou", "丽水": "Lishui",
    "合肥": "Hefei", "芜湖": "Wuhu", "蚌埠": "Bengbu", "淮南": "Huainan",
    "马鞍山": "Maanshan", "淮北": "Huaibei", "铜陵": "Tongling", "安庆": "Anqing",
    "黄山": "Huangshan", "滁州": "Chuzhou", "阜阳": "Fuyang", "宿州": "Suzhou",
    "六安": "Luan", "亳州": "Bozhou", "池州": "Chizhou", "宣城": "Xuancheng",
    "福州": "Fuzhou", "厦门": "Xiamen", "莆田": "Putian", "三明": "Sanming",
    "泉州": "Quanzhou", "漳州": "Zhangzhou", "南平": "Nanping", "龙岩": "Longyan",
    "宁德": "Ningde",
    "南昌": "Nanchang", "景德镇": "Jingdezhen", "萍乡": "Pingxiang", "九江": "Jiujiang",
    "新余": "Xinyu", "鹰潭": "Yingtan", "赣州": "Ganzhou", "吉安": "Jian",
    "宜春": "Yichun", "抚州": "Fuzhou", "上饶": "Shangrao",
    "济南": "Jinan", "青岛": "Qingdao", "淄博": "Zibo", "枣庄": "Zaozhuang",
    "东营": "Dongying", "烟台": "Yantai", "潍坊": "Weifang", "济宁": "Jining",
    "泰安": "Taian", "威海": "Weihai", "日照": "Rizhao", "临沂": "Linyi",
    "德州": "Dezhou", "聊城": "Liaocheng", "滨州": "Binzhou", "菏泽": "Heze",
    "郑州": "Zhengzhou", "开封": "Kaifeng", "洛阳": "Luoyang", "平顶山": "Pingdingshan",
    "安阳": "Anyang", "鹤壁": "Hebi", "新乡": "Xinxiang", "焦作": "Jiaozuo",
    "濮阳": "Puyang", "许昌": "Xuchang", "漯河": "Luohe", "三门峡": "Sanmenxia",
    "南阳": "Nanyang", "商丘": "Shangqiu", "信阳": "Xinyang", "周口": "Zhoukou",
    "驻马店": "Zhumadian", "济源": "Jiyuan",
    "武汉": "Wuhan", "黄石": "Huangshi", "十堰": "Shiyan", "宜昌": "Yichang",
    "襄阳": "Xiangyang", "鄂州": "Ezhou", "荆门": "Jingmen", "孝感": "Xiaogan",
    "荆州": "Jingzhou", "黄冈": "Huanggang", "咸宁": "Xianning", "随州": "Suizhou",
    "恩施": "Enshi",
    "长沙": "Changsha", "株洲": "Zhuzhou", "湘潭": "Xiangtan", "衡阳": "Hengyang",
    "邵阳": "Shaoyang", "岳阳": "Yueyang", "常德": "Changde", "张家界": "Zhangjiajie",
    "益阳": "Yiyang", "郴州": "Chenzhou", "永州": "Yongzhou", "怀化": "Huaihua",
    "娄底": "Loudi", "湘西": "Xiangxi",
    "广州": "Guangzhou", "韶关": "Shaoguan", "深圳": "Shenzhen", "珠海": "Zhuhai",
    "汕头": "Shantou", "佛山": "Foshan", "江门": "Jiangmen", "湛江": "Zhanjiang",
    "茂名": "Maoming", "肇庆": "Zhaoqing", "惠州": "Huizhou", "梅州": "Meizhou",
    "汕尾": "Shanwei", "河源": "Heyuan", "阳江": "Yangjiang", "清远": "Qingyuan",
    "东莞": "Dongguan", "中山": "Zhongshan", "潮州": "Chaozhou", "揭阳": "Jieyang",
    "云浮": "Yunfu",
    "南宁": "Nanning", "柳州": "Liuzhou", "桂林": "Guilin", "梧州": "Wuzhou",
    "北海": "Beihai", "防城港": "Fangchenggang", "钦州": "Qinzhou", "贵港": "Guigang",
    "玉林": "Yulin", "百色": "Baise", "贺州": "Hezhou", "河池": "Hechi",
    "来宾": "Laibin", "崇左": "Chongzuo",
    "海口": "Haikou", "三亚": "Sanya", "三沙": "Sansha", "儋州": "Danzhou",
    "成都": "Chengdu", "自贡": "Zigong", "攀枝花": "Panzhihua", "泸州": "Luzhou",
    "德阳": "Deyang", "绵阳": "Mianyang", "广元": "Guangyuan", "遂宁": "Suining",
    "内江": "Neijiang", "乐山": "Leshan", "南充": "Nanchong", "眉山": "Meishan",
    "宜宾": "Yibin", "广安": "Guangan", "达州": "Dazhou", "雅安": "Yaan",
    "巴中": "Bazhong", "资阳": "Ziyang",
    "贵阳": "Guiyang", "六盘水": "Liupanshui", "遵义": "Zunyi", "安顺": "Anshun",
    "毕节": "Bijie", "铜仁": "Tongren",
    "昆明": "Kunming", "曲靖": "Qujing", "玉溪": "Yuxi", "保山": "Baoshan",
    "昭通": "Zhaotong", "丽江": "Lijiang", "普洱": "Puer", "临沧": "Lincang",
    "楚雄": "Chuxiong", "红河": "Honghe", "文山": "Wenshan", "西双版纳": "Xishuangbanna",
    "大理": "Dali", "迪庆": "Diqing",
    "拉萨": "Lhasa", "日喀则": "Shigatse", "昌都": "Chamdo", "林芝": "Nyingchi",
    "山南": "Shannan", "那曲": "Nagqu",
    "西安": "Xian", "铜川": "Tongchuan", "宝鸡": "Baoji", "咸阳": "Xianyang",
    "渭南": "Weinan", "延安": "Yanan", "汉中": "Hanzhong", "榆林": "Yulin",
    "安康": "Ankang", "商洛": "Shangluo",
    "兰州": "Lanzhou", "嘉峪关": "Jiayuguan", "金昌": "Jinchang", "白银": "Baiyin",
    "天水": "Tianshui", "武威": "Wuwei", "张掖": "Zhangye", "平凉": "Pingliang",
    "酒泉": "Jiuquan", "庆阳": "Qingyang", "定西": "Dingxi", "陇南": "Longnan",
    "西宁": "Xining", "海东": "Haidong",
    "银川": "Yinchuan", "石嘴山": "Shizuishan", "吴忠": "Wuzhong", "固原": "Guyuan",
    "中卫": "Zhongwei",
    "乌鲁木齐": "Urumqi", "克拉玛依": "Karamay", "吐鲁番": "Turpan", "哈密": "Hami",
}

# =============================================================================
# Province code prefix -> Pinyin (province name, official romanization for
# autonomous regions). Keyed by the first two digits of the 4-digit city
# code in core.location.CITY_CODE_MAPPING.
# =============================================================================

PROVINCE_PINYIN: Dict[str, str] = {
    "13": "Hebei", "14": "Shanxi", "15": "Nei Mongol",
    "21": "Liaoning", "22": "Jilin", "23": "Heilongjiang",
    "32": "Jiangsu", "33": "Zhejiang", "34": "Anhui", "35": "Fujian",
    "36": "Jiangxi", "37": "Shandong",
    "41": "Henan", "42": "Hubei", "43": "Hunan",
    "44": "Guangdong", "45": "Guangxi", "46": "Hainan",
    "51": "Sichuan", "52": "Guizhou", "53": "Yunnan", "54": "Xizang",
    "61": "Shaanxi", "62": "Gansu", "63": "Qinghai", "64": "Ningxia", "65": "Xinjiang",
}

MUNICIPALITY_PREFIXES = ("11", "12", "31", "50")


def to_location_city(chinese_city: Optional[str]) -> Optional[str]:
    """Convert a Chinese city name to "Pinyin, Province" (or None).

    Municipalities (Beijing/Shanghai/Tianjin/Chongqing) repeat the city
    name as the province segment: "Shanghai, Shanghai". Autonomous region
    provinces use official romanization (e.g. "Nei Mongol", which contains
    a space — downstream must split on ", " not on whitespace).
    """
    if not chinese_city:
        return None

    city_code = CITY_CODE_MAPPING.get(chinese_city)
    if city_code is None:
        return None

    city_pinyin = CITY_PINYIN.get(chinese_city)
    if city_pinyin is None:
        return None

    prefix = city_code[:2]
    if prefix in MUNICIPALITY_PREFIXES:
        return f"{city_pinyin}, {city_pinyin}"

    province_pinyin = PROVINCE_PINYIN.get(prefix)
    if province_pinyin is None:
        return None

    return f"{city_pinyin}, {province_pinyin}"


# =============================================================================
# Train station name -> city (for TRAIN category's arrivalStation field)
# =============================================================================
# Most station names are the city name plus a directional/qualifier suffix
# (e.g. "上海虹桥", "无锡东") — resolved via longest-prefix match against
# CITY_CODE_MAPPING's keys. A small number of stations don't start with
# their city's name at all; those go in this alias table. (Cross-checked
# against reimbursement-helper's full station->location-ID table — every
# other station in that table resolves via prefix match, so this list is
# exhaustive relative to that source, not a hand-picked subset.)

STATION_TO_CITY: Dict[str, str] = {
    "汉口": "武汉",
    "武昌": "武汉",
    "临平南": "杭州",
    "中川机场东": "兰州",
    "河东机场": "银川",
}

# Reverse index: lowercase pinyin -> Chinese city, for English/pinyin LLM
# city values outside get_llm_city's ~44-city alias table (e.g. "JIAXING",
# "Nantong"). Built programmatically from CITY_PINYIN; pinyin spellings
# shared by multiple cities (taizhou, fuzhou, yichun, yulin, suzhou) are
# EXCLUDED — without province context, guessing is worse than null. Note
# common big cities colliding here (e.g. Suzhou -> 苏州) still resolve via
# the alias table upstream, so only genuinely ambiguous inputs return None.
_pinyin_counts: Dict[str, int] = {}
for _py in CITY_PINYIN.values():
    _pinyin_counts[_py.lower()] = _pinyin_counts.get(_py.lower(), 0) + 1
PINYIN_TO_CITY: Dict[str, str] = {
    py.lower(): city
    for city, py in CITY_PINYIN.items()
    if _pinyin_counts[py.lower()] == 1
}
del _pinyin_counts, _py


def resolve_station_city(station: Optional[str]) -> Optional[str]:
    """Resolve a train station name to its city, or None if unresolvable.

    Normalizes real-world OCR variants before lookup: leading/trailing
    whitespace (ASCII + fullwidth + newlines — str.strip() covers all) and
    one trailing 站 suffix ("汉口站" -> "汉口"). The alias/prefix tables
    hold canonical station names only.
    """
    if not station or not isinstance(station, str):
        return None
    station = station.strip()
    if station.endswith("站"):
        station = station[:-1].strip()
    if not station:
        return None

    if station in STATION_TO_CITY:
        return STATION_TO_CITY[station]

    # Longest-prefix match against known city names (so "上海虹桥" and
    # "上海南" both resolve to "上海" rather than a shorter false match).
    candidates = [c for c in CITY_CODE_MAPPING if station.startswith(c)]
    if not candidates:
        return None
    return max(candidates, key=len)


def _llm_city_to_chinese(ocr: Dict) -> Optional[str]:
    """LLM-extracted city, normalized to Chinese.

    get_llm_city handles the ~44-city English alias table (incl. legacy
    names like Peking/Canton) and 市-suffix stripping, but returns the
    RAW English string when the alias table misses. Catch that case with
    the CITY_PINYIN reverse index; ambiguous pinyin stays unresolved.
    """
    city_raw = ocr.get("city")
    if city_raw is not None and not isinstance(city_raw, str):
        # Untrusted LLM output: non-string city would crash get_llm_city's regex.
        return None
    city = get_llm_city(ocr)
    if not city:
        return None
    city = city.strip()
    if city in CITY_CODE_MAPPING:
        return city
    # Still English/pinyin: normalize spaces and apostrophes ("Xi'an" -> xian)
    key = city.strip().replace(" ", "").replace("'", "").lower()
    return PINYIN_TO_CITY.get(key)


def extract_location_city(ocr: Dict, category: str) -> Optional[str]:
    """Compute locationCity for a group from its OCR dict + category.

    locationCity means the ACTUAL place of consumption (best-effort), not
    the seller's registered address. Mirrors core.location.extract_city's
    per-category priority chains but NEVER falls back to a default city —
    every chain that bottoms out returns None (see module docstring).
    """
    # Never-raise boundary: the writer must not crash on untrusted OCR types,
    # and the on-disk OCR cache makes any crash deterministic across re-runs
    # (mirrors postprocess.py's try/except around extract_city).
    try:
        return _extract_location_city_impl(ocr, category)
    except Exception:
        return None


def _extract_location_city_impl(ocr: Dict, category: str) -> Optional[str]:
    if category in ("RIDEHAILING_INVOICE", "RIDEHAILING_RECEIPT", "HOTEL_FOLIO"):
        # Ride-hailing: tax ID is the platform's registered address, not the
        # trip's city. Folio: the folio's own city field IS the hotel's
        # location; folios carry no meaningful vendorTaxId.
        llm_city = _llm_city_to_chinese(ocr)
        return to_location_city(llm_city) if llm_city else None

    if category == "TRAIN":
        arrival_station = ocr.get("arrivalStation")
        city = resolve_station_city(arrival_station)
        if city:
            return to_location_city(city)
        llm_city = _llm_city_to_chinese(ocr)
        return to_location_city(llm_city) if llm_city else None

    tax_id = ocr.get("vendorTaxId")
    if tax_id and isinstance(tax_id, str):
        city = extract_city_from_tax_id(tax_id)
        if city:
            result = to_location_city(city)
            if result:
                return result

    llm_city = _llm_city_to_chinese(ocr)
    if llm_city:
        result = to_location_city(llm_city)
        if result:
            return result

    return None
