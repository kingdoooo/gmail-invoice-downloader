"""Tests for scripts/core/location_city.py — locationCity static tables and conversion."""
from core.location import CITY_CODE_MAPPING
from core.location_city import (
    CITY_PINYIN,
    PROVINCE_PINYIN,
    to_location_city,
)


class TestTableCompleteness:
    def test_city_pinyin_keys_exactly_match_city_code_mapping(self):
        # Both directions: no missing cities (locationCity would silently be
        # None) and no orphan entries (typo'd key that CITY_CODE_MAPPING
        # can't resolve would be dead weight).
        missing = sorted(set(CITY_CODE_MAPPING) - set(CITY_PINYIN))
        extra = sorted(set(CITY_PINYIN) - set(CITY_CODE_MAPPING))
        assert missing == [], f"CITY_PINYIN missing entries for: {missing}"
        assert extra == [], f"CITY_PINYIN has keys not in CITY_CODE_MAPPING: {extra}"

    def test_every_city_code_mapping_key_produces_location_city(self):
        # Spec test item 1: every known city must round-trip end-to-end,
        # not merely have a CITY_PINYIN entry (also proves every province
        # prefix in actual use resolves).
        unresolved = [c for c in CITY_CODE_MAPPING if to_location_city(c) is None]
        assert unresolved == [], f"to_location_city returned None for: {unresolved}"

    def test_all_city_pinyin_values_are_ascii_letters(self):
        non_ascii = {c: p for c, p in CITY_PINYIN.items() if not p.isalpha() or not p.isascii()}
        assert non_ascii == {}, f"non-ASCII-letter pinyin values: {non_ascii}"

    def test_all_non_municipality_province_prefixes_covered(self):
        municipality_prefixes = {"11", "12", "31", "50"}
        prefixes = {code[:2] for code in CITY_CODE_MAPPING.values()} - municipality_prefixes
        missing = prefixes - set(PROVINCE_PINYIN.keys())
        assert missing == set(), f"PROVINCE_PINYIN missing prefixes: {missing}"


class TestTableSpotChecks:
    """Completeness tests can't catch a WRONG mapping (e.g. 嘉兴 -> "Nantong"
    would pass every key-set/regex check). Spot-check concrete values:
    every province's capital + one non-capital city, all municipalities,
    and all 5 colliding-pinyin pairs. ~60 explicit assertions for a
    307-entry hand-built table."""

    SPOT = {
        # 直辖市
        "北京": "Beijing, Beijing", "上海": "Shanghai, Shanghai",
        "天津": "Tianjin, Tianjin", "重庆": "Chongqing, Chongqing",
        # 河北 / 山西 / 内蒙古
        "石家庄": "Shijiazhuang, Hebei", "唐山": "Tangshan, Hebei",
        "太原": "Taiyuan, Shanxi", "大同": "Datong, Shanxi",
        "呼和浩特": "Hohhot, Nei Mongol", "包头": "Baotou, Nei Mongol",
        # 东北
        "沈阳": "Shenyang, Liaoning", "大连": "Dalian, Liaoning",
        "长春": "Changchun, Jilin", "吉林": "Jilin, Jilin",
        "哈尔滨": "Harbin, Heilongjiang", "大庆": "Daqing, Heilongjiang",
        # 华东
        "南京": "Nanjing, Jiangsu", "无锡": "Wuxi, Jiangsu",
        "杭州": "Hangzhou, Zhejiang", "嘉兴": "Jiaxing, Zhejiang",
        "合肥": "Hefei, Anhui", "芜湖": "Wuhu, Anhui",
        "福州": "Fuzhou, Fujian", "厦门": "Xiamen, Fujian",
        "南昌": "Nanchang, Jiangxi", "九江": "Jiujiang, Jiangxi",
        "济南": "Jinan, Shandong", "青岛": "Qingdao, Shandong",
        # 中南
        "郑州": "Zhengzhou, Henan", "洛阳": "Luoyang, Henan",
        "武汉": "Wuhan, Hubei", "宜昌": "Yichang, Hubei",
        "长沙": "Changsha, Hunan", "岳阳": "Yueyang, Hunan",
        "广州": "Guangzhou, Guangdong", "深圳": "Shenzhen, Guangdong",
        "南宁": "Nanning, Guangxi", "桂林": "Guilin, Guangxi",
        "海口": "Haikou, Hainan", "三亚": "Sanya, Hainan",
        # 西南
        "成都": "Chengdu, Sichuan", "绵阳": "Mianyang, Sichuan",
        "贵阳": "Guiyang, Guizhou", "遵义": "Zunyi, Guizhou",
        "昆明": "Kunming, Yunnan", "丽江": "Lijiang, Yunnan",
        "拉萨": "Lhasa, Xizang", "林芝": "Nyingchi, Xizang",
        # 西北
        "西安": "Xian, Shaanxi", "宝鸡": "Baoji, Shaanxi",
        "兰州": "Lanzhou, Gansu", "天水": "Tianshui, Gansu",
        "西宁": "Xining, Qinghai", "海东": "Haidong, Qinghai",
        "银川": "Yinchuan, Ningxia", "中卫": "Zhongwei, Ningxia",
        "乌鲁木齐": "Urumqi, Xinjiang", "哈密": "Hami, Xinjiang",
        # 5 组同拼音城市对（两侧都断言，锁死撞键正确性）
        "泰州": "Taizhou, Jiangsu", "台州": "Taizhou, Zhejiang",
        "抚州": "Fuzhou, Jiangxi",
        "伊春": "Yichun, Heilongjiang", "宜春": "Yichun, Jiangxi",
        "玉林": "Yulin, Guangxi", "榆林": "Yulin, Shaanxi",
        "苏州": "Suzhou, Jiangsu", "宿州": "Suzhou, Anhui",
    }

    def test_spot_check_values(self):
        wrong = {
            city: (to_location_city(city), expected)
            for city, expected in self.SPOT.items()
            if to_location_city(city) != expected
        }
        assert wrong == {}, f"wrong mappings (got, expected): {wrong}"


class TestToLocationCity:
    def test_ordinary_city(self):
        assert to_location_city("无锡") == "Wuxi, Jiangsu"

    def test_municipality_repeats_city_name(self):
        assert to_location_city("上海") == "Shanghai, Shanghai"

    def test_taizhou_jiangsu_vs_zhejiang_disambiguation(self):
        # 泰州 (Jiangsu, code 3212) and 台州 (Zhejiang, code 3310) share pinyin "Taizhou"
        assert to_location_city("泰州") == "Taizhou, Jiangsu"
        assert to_location_city("台州") == "Taizhou, Zhejiang"

    def test_shaanxi_vs_shanxi_spelling(self):
        assert to_location_city("西安") == "Xian, Shaanxi"  # 陕西省
        assert to_location_city("太原") == "Taiyuan, Shanxi"  # 山西省

    def test_autonomous_region_romanization(self):
        assert to_location_city("拉萨") == "Lhasa, Xizang"
        assert to_location_city("呼和浩特") == "Hohhot, Nei Mongol"
        assert to_location_city("南宁") == "Nanning, Guangxi"
        assert to_location_city("乌鲁木齐") == "Urumqi, Xinjiang"
        assert to_location_city("银川") == "Yinchuan, Ningxia"

    def test_unknown_county_level_city_returns_none(self):
        assert to_location_city("昆山") is None

    def test_none_and_empty_input_return_none(self):
        assert to_location_city(None) is None
        assert to_location_city("") is None
