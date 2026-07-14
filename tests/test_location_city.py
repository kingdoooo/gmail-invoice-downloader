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


from core.location_city import extract_location_city, resolve_station_city


class TestResolveStationCity:
    def test_alias_hankou_to_wuhan(self):
        assert resolve_station_city("汉口") == "武汉"

    def test_alias_wuchang_to_wuhan(self):
        assert resolve_station_city("武昌") == "武汉"

    def test_prefix_match_shanghai_hongqiao(self):
        assert resolve_station_city("上海虹桥") == "上海"

    def test_prefix_match_wuxi_east(self):
        assert resolve_station_city("无锡东") == "无锡"

    def test_ocr_variants_are_normalized(self):
        # Real OCR output isn't canonical: trailing 站, ASCII/fullwidth
        # whitespace, newlines. The 129/129 coverage claim only holds for
        # canonical keys, so lookup must normalize first.
        assert resolve_station_city("汉口站") == "武汉"
        assert resolve_station_city(" 武昌站 ") == "武汉"
        assert resolve_station_city("　上海虹桥　") == "上海"  # fullwidth spaces
        assert resolve_station_city("无锡东\n") == "无锡"

    def test_unknown_station_returns_none(self):
        assert resolve_station_city("某某未知站") is None

    def test_none_input_returns_none(self):
        assert resolve_station_city(None) is None


class TestEnglishCityReverseIndex:
    def test_english_city_outside_alias_table_resolves(self):
        # ENGLISH_TO_CHINESE_CITY only covers ~44 cities; JIAXING/Nantong
        # are not in it. The CITY_PINYIN reverse index must catch these.
        assert extract_location_city({"city": "JIAXING"}, "HOTEL_FOLIO") == "Jiaxing, Zhejiang"
        assert extract_location_city({"city": "Nantong"}, "HOTEL_FOLIO") == "Nantong, Jiangsu"

    def test_alias_table_city_still_resolves(self):
        assert extract_location_city({"city": "WUXI"}, "HOTEL_FOLIO") == "Wuxi, Jiangsu"

    def test_colliding_pinyin_without_province_context_returns_none(self):
        # "Taizhou" is 泰州(Jiangsu) or 台州(Zhejiang) — guessing is worse
        # than null. Taizhou/Yichun/Yulin are absent from the alias table,
        # so they hit the reverse index, which excludes collisions.
        assert extract_location_city({"city": "Taizhou"}, "HOTEL_FOLIO") is None

    def test_alias_table_resolves_dominant_city_for_fuzhou_suzhou(self):
        # Fuzhou/Suzhou also collide (福州/抚州, 苏州/宿州), but the
        # pre-existing 44-city alias table maps them to the dominant city
        # (福州, 苏州) and alias hits take precedence over the reverse
        # index's refusal — deliberate: the table was curated for the
        # overwhelmingly common cases.
        assert extract_location_city({"city": "Fuzhou"}, "HOTEL_FOLIO") == "Fuzhou, Fujian"
        assert extract_location_city({"city": "Fu Zhou"}, "HOTEL_FOLIO") == "Fuzhou, Fujian"
        assert extract_location_city({"city": "Suzhou"}, "HOTEL_FOLIO") == "Suzhou, Jiangsu"

    def test_unknown_english_city_returns_none(self):
        assert extract_location_city({"city": "Kunshan"}, "HOTEL_FOLIO") is None


class TestExtractLocationCity:
    def test_ridehailing_uses_llm_city_only(self):
        # vendorTaxId city (Tianjin, platform HQ) must NOT be used —
        # ride-hailing city must come from the trip's own "city" field.
        ocr = {"city": "南京", "vendorTaxId": "91120000000000000X"}
        assert extract_location_city(ocr, "RIDEHAILING_RECEIPT") == "Nanjing, Jiangsu"

    def test_ridehailing_no_city_returns_none(self):
        ocr = {"vendorTaxId": "913202MA1XXXXXXXXX"}
        assert extract_location_city(ocr, "RIDEHAILING_INVOICE") is None

    def test_hotel_folio_ignores_tax_id(self):
        # Folio has no meaningful vendorTaxId; even if OCR hallucinates one,
        # the folio branch must only trust the folio's own city field.
        ocr = {"vendorTaxId": "91120000000000000X"}
        assert extract_location_city(ocr, "HOTEL_FOLIO") is None

    def test_train_uses_arrival_station(self):
        ocr = {"arrivalStation": "无锡东"}
        assert extract_location_city(ocr, "TRAIN") == "Wuxi, Jiangsu"

    def test_train_station_unresolvable_falls_back_to_llm_city(self):
        ocr = {"arrivalStation": "某某未知站", "city": "杭州"}
        assert extract_location_city(ocr, "TRAIN") == "Hangzhou, Zhejiang"

    def test_meal_uses_vendor_tax_id_city(self):
        ocr = {"vendorTaxId": "913202MA1XXXXXXXXX"}  # 3202 -> 无锡
        assert extract_location_city(ocr, "MEAL") == "Wuxi, Jiangsu"

    def test_all_chains_exhausted_returns_none_not_hangzhou(self):
        ocr = {}
        assert extract_location_city(ocr, "MEAL") is None


class TestUntrustedOcrTypes:
    """LLM OCR output is untrusted JSON: an all-digit vendorTaxId can arrive
    as an unquoted JSON number, city/arrivalStation as non-strings. The
    expense_data writer must get None back, never an exception — a raise
    kills all Step 9 deliverables, and the on-disk OCR cache makes the
    crash deterministic on every re-run."""

    def test_int_vendor_tax_id_returns_none(self):
        # All-digit tax id emitted as a JSON number, not a string.
        assert extract_location_city({"vendorTaxId": 913202001234567890}, "MEAL") is None

    def test_int_city_returns_none(self):
        assert extract_location_city({"city": 320200}, "HOTEL_FOLIO") is None

    def test_list_city_returns_none(self):
        assert extract_location_city({"city": ["杭州"]}, "RIDEHAILING_RECEIPT") is None

    def test_int_arrival_station_returns_none(self):
        assert extract_location_city({"arrivalStation": 12306}, "TRAIN") is None

    def test_whitespace_padded_chinese_city_resolves(self):
        # M1: " 杭州 " previously failed the CITY_CODE_MAPPING membership
        # check because it ran on the unstripped value.
        assert extract_location_city({"city": " 杭州 "}, "HOTEL_FOLIO") == "Hangzhou, Zhejiang"
