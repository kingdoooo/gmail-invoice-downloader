# expense_data.json locationCity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Scope change (2026-07-14 final):** the original plan also added a `mealType` field. That was cut after a second review round — meal-type assignment (coffee detection + random 中餐/晚餐) is a Concur-specific concern and moved to the future Concur submission Skill. Full logic spec + reference implementation handed off in `docs/handoff/2026-07-14-meal-type-for-concur-skill.md`. This plan is locationCity only.

**Goal:** Add a `locationCity` field (pinyin `"City, Province"`, e.g. `"Wuxi, Jiangsu"`) to every `groups[]` entry in `expense_data.json`, computed deterministically at write time from static lookup tables, with no silent city fallback.

**Architecture:** One new pure-function module (`scripts/core/location_city.py`) sits beside the existing `scripts/core/location.py` snapshot without modifying it. `scripts/expense_data_writer.py` calls into it when building each group, bumping `SCHEMA_VERSION` from `"1.0"` to `"1.1"`. No changes to `postprocess.py`'s Step 6 OCR pipeline, no new LLM prompt fields, no new dependencies.

**Tech Stack:** Python 3.10+ stdlib only. Test with `pytest`.

## Global Constraints

- Separator between city and province is exactly `", "` (comma + space): `"Wuxi, Jiangsu"`, `"Shanghai, Shanghai"`.
- Autonomous regions use official romanization: Guangxi, Xizang, Xinjiang, "Nei Mongol" (contains a space), Ningxia.
- When city cannot be determined, `locationCity` is JSON `null` — never fall back to a default city (no "Hangzhou" silent fallback, unlike `core/location.py`'s `extract_city`).
- `core/location.py`, `core/classify.py`, `core/matching.py` are upstream snapshots — **do not modify them**. New logic goes in a new local-only module.
- `orphans[]` and `unparsed[]` entries do NOT get the new field — only `groups[]`.
- `SCHEMA_VERSION` bumps `"1.0"` → `"1.1"` in `scripts/expense_data_writer.py`. `missing.json`'s separate `schema_version` stays `"1.0"` — do not touch any missing.json test assertion.
- No new dependencies (no pypinyin). No OCR prompt changes.
- Do NOT implement any mealType/coffee-keyword logic in this repo — that is the Concur Skill's job (see handoff doc above).
- `locationCity` semantics = **actual place of consumption** (best-effort), NOT the seller's registered address. Consequence: hotel pairs prefer the folio's `city` over the invoice tax-id city (centralized-billing entities register elsewhere); the tax id is only a fallback.
- **Mandatory pre-commit secret scan** (per `~/.codex/AGENTS.md` / house rules): every commit step below includes a `git diff --cached | grep -nEi ...` scan line. Run it after `git add` and BEFORE `git commit`. Expected output is empty (grep exits 1). If ANYTHING matches, STOP — show the matches to the user, do not auto-scrub, do not commit.

---

## File Structure

| File | Responsibility |
|---|---|
| `scripts/core/location_city.py` (new) | Static tables (`CITY_PINYIN`, `PROVINCE_PINYIN`, `STATION_TO_CITY`) + two pure functions: `to_location_city()` and `extract_location_city()`. No upstream snapshot conflict — new local module. |
| `scripts/expense_data_writer.py` (modify) | Import the new module; compute `locationCity` per group in `_hotel_groups`, `_ridehailing_groups`, `_single_doc_groups`; bump `SCHEMA_VERSION`. |
| `scripts/core/__init__.py` (modify) | Append Modifications-from-source note documenting the new local module. |
| `SKILL.md` (modify) | Update the one-line expense_data.json description (schema v1.0 → v1.1, mention locationCity). (The output-tree comment at line ~331 doesn't mention a schema version — no change needed there.) |
| `tests/test_location_city.py` (new) | Table completeness, `to_location_city()`, `extract_location_city()`, station parsing. |
| `tests/test_expense_data_writer.py` (modify) | Schema version bump assertions; new assertions for `locationCity` per group type; orphans/unparsed exclusion. |

---

## Task 1: `location_city.py` — static tables + `to_location_city()`

**Files:**
- Create: `scripts/core/location_city.py`
- Test: `tests/test_location_city.py`

**Interfaces:**
- Consumes: `scripts.core.location.CITY_CODE_MAPPING` (dict, Chinese city name → 4-digit code string), already defined in `scripts/core/location.py`. (English→Chinese normalization is Task 2's concern: `get_llm_city`'s ~44-city alias table first, then a reverse index built from this task's `CITY_PINYIN`.)
- Produces: `CITY_PINYIN: Dict[str, str]`, `PROVINCE_PINYIN: Dict[str, str]`, `MUNICIPALITY_PREFIXES: Tuple[str, ...]`, `to_location_city(chinese_city: Optional[str]) -> Optional[str]` — consumed by Task 2's `extract_location_city` (and transitively by Task 3's writer wiring).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_location_city.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core.location_city'`

- [ ] **Step 3: Write the static tables and `to_location_city()`**

Create `scripts/core/location_city.py`:

```python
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

from .location import CITY_CODE_MAPPING

# =============================================================================
# City -> Pinyin
# =============================================================================
# Reverse of reimbursement-helper's englishToChinese table (pinyin -> Chinese),
# with duplicate-pinyin gaps filled in (that table can only hold one Chinese
# city per pinyin spelling; entries below marked "gap fill" were missing from
# the source table because a different city already claimed that pinyin key).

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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: All `TestTableCompleteness` and `TestToLocationCity` tests PASS. If `test_every_city_code_mapping_key_has_pinyin` fails, it will print the exact missing Chinese city names — add them to `CITY_PINYIN` and re-run.

- [ ] **Step 5: Commit**

```bash
git add scripts/core/location_city.py tests/test_location_city.py
# Secret scan (mandatory, see Global Constraints) — expect NO output; if anything matches, STOP and report
git diff --cached | grep -nEi 'AKIA|ASIA|aws_(access|secret)|ghp_|gho_|sk-[A-Za-z0-9]|xox[bp]-|Bearer |BEGIN (RSA|OPENSSH|EC) PRIVATE KEY|password\s*=|passwd|api[_-]?key\s*[:=]' || echo "secret scan clean"
git commit -m "feat(core): add location_city static tables + to_location_city()"
```

---

## Task 2: `location_city.py` — station parsing + `extract_location_city()`

**Files:**
- Modify: `scripts/core/location_city.py`
- Modify: `tests/test_location_city.py`

**Interfaces:**
- Consumes: `to_location_city()` from Task 1; `core.location.extract_city_from_tax_id`, `core.location.get_llm_city` (both already exist in `scripts/core/location.py`).
- Produces: `STATION_TO_CITY: Dict[str, str]`, `PINYIN_TO_CITY: Dict[str, str]` (derived reverse index, collision-free subset), `resolve_station_city(station: Optional[str]) -> Optional[str]`, `extract_location_city(ocr: Dict[str, Any], category: str) -> Optional[str]` — the last is used by Task 3 (`expense_data_writer.py`).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_location_city.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: FAIL with `ImportError: cannot import name 'extract_location_city'`

- [ ] **Step 3: Implement station parsing and the extraction chain**

In `scripts/core/location_city.py`, extend the existing import (do not add a second import statement):

```python
from .location import CITY_CODE_MAPPING, extract_city_from_tax_id, get_llm_city
```

Then append these definitions at the end of the file:

```python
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
    if not station:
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
    city = get_llm_city(ocr)
    if not city:
        return None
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
    if tax_id:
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_location_city.py -v`
Expected: All tests PASS, including the new `TestResolveStationCity` and `TestExtractLocationCity` classes.

- [ ] **Step 5: Commit**

```bash
git add scripts/core/location_city.py tests/test_location_city.py
# Secret scan (mandatory, see Global Constraints) — expect NO output; if anything matches, STOP and report
git diff --cached | grep -nEi 'AKIA|ASIA|aws_(access|secret)|ghp_|gho_|sk-[A-Za-z0-9]|xox[bp]-|Bearer |BEGIN (RSA|OPENSSH|EC) PRIVATE KEY|password\s*=|passwd|api[_-]?key\s*[:=]' || echo "secret scan clean"
git commit -m "feat(core): add station resolution + extract_location_city() chain"
```

---


## Task 3: Wire locationCity into `expense_data_writer.py`

**Files:**
- Modify: `scripts/expense_data_writer.py`
- Modify: `scripts/download-invoices.py` (two stale `schema v1.0` comments only)
- Modify: `tests/test_expense_data_writer.py`

**Interfaces:**
- Consumes: `core.location_city.extract_location_city(ocr: Dict, category: str) -> Optional[str]` (Task 2).
- Produces: every dict in `payload["groups"]` gains a `"locationCity"` key. `SCHEMA_VERSION` becomes `"1.1"`.

- [ ] **Step 1: Write the failing tests**

First, update the existing schema-version assertions in `tests/test_expense_data_writer.py`. Read the file to confirm current line numbers, then apply:

```python
# tests/test_expense_data_writer.py — change these three assertions:
#   Line ~28: assert SCHEMA_VERSION == "1.0"        -> "1.1"
#   Line ~62: assert payload["schema_version"] == "1.0"   -> "1.1"
#   Line ~351: assert payload["schema_version"] == "1.0"  -> "1.1"
```

Apply with Edit tool (exact old/new strings):
- `def test_schema_version_is_1_0(self):\n        assert SCHEMA_VERSION == "1.0"` → `def test_schema_version_is_1_1(self):\n        assert SCHEMA_VERSION == "1.1"`
- Each `assert payload["schema_version"] == "1.0"` → `assert payload["schema_version"] == "1.1"` (there are two occurrences in this file; use replace_all or handle individually with enough surrounding context per occurrence).

Then append new test classes to `tests/test_expense_data_writer.py`:

```python
class TestLocationCityField:
    def test_hotel_pair_prefers_folio_city_over_invoice_tax_id(self, tmp_path):
        # locationCity = actual place of consumption. The folio's city is
        # where the hotel IS; the invoice tax id is where the billing
        # entity is REGISTERED (centralized billing can differ). Folio wins.
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-B",
            "vendorName": "万怡集团开票主体",
            "vendorTaxId": "91110000000000000X",  # 1101 -> Beijing (centralized billing HQ)
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-B",
            "hotelName": "无锡万怡",
            "city": "WUXI",  # where the stay actually happened
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        agg = build_aggregation(matching, [inv, fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, fol],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        hotel_groups = [g for g in payload["groups"] if g["category"] == "HOTEL"]
        assert hotel_groups[0]["locationCity"] == "Wuxi, Jiangsu"

    def test_hotel_pair_falls_back_to_invoice_tax_id_when_folio_has_no_city(self, tmp_path):
        inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 1280.00,
            "transactionDate": "2026-03-19",
            "remark": "HT-C",
            "vendorName": "无锡万怡",
            "vendorTaxId": "913202MA1XXXXXXXXX",  # 3202 -> Wuxi
        }, path=str(tmp_path / "pdfs" / "inv.pdf"))
        fol = _agg_record("HOTEL_FOLIO", {
            "balance": 1280.00,
            "checkOutDate": "2026-03-19",
            "confirmationNo": "HT-C",
            "hotelName": "无锡万怡",
        }, path=str(tmp_path / "pdfs" / "fol.pdf"))

        matching = do_all_matching([inv, fol])
        agg = build_aggregation(matching, [inv, fol])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, fol],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        hotel_groups = [g for g in payload["groups"] if g["category"] == "HOTEL"]
        assert hotel_groups[0]["locationCity"] == "Wuxi, Jiangsu"

    def test_ridehailing_pair_prefers_receipt_city_over_invoice_tax_id(self, tmp_path):
        inv = _agg_record("RIDEHAILING_INVOICE", {
            "transactionAmount": 139.80,
            "transactionDate": "2026-04-05",
            "vendorName": "滴滴",
            "vendorTaxId": "91110000000000000X",  # Beijing HQ -- must be ignored
        }, path=str(tmp_path / "pdfs" / "didi_inv.pdf"))
        rec = _agg_record("RIDEHAILING_RECEIPT", {
            "totalAmount": 139.80,
            "transactionDate": "2026-04-05",
            "city": "南京",
        }, path=str(tmp_path / "pdfs" / "didi_trip.pdf"))

        matching = do_all_matching([inv, rec])
        agg = build_aggregation(matching, [inv, rec])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[inv, rec],
            aggregation=agg, data_source="gmail",
            date_range=("2026-04-01", "2026-05-01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        rh_groups = [g for g in payload["groups"] if g["category"] == "RIDEHAILING"]
        assert rh_groups[0]["locationCity"] == "Nanjing, Jiangsu"

    def test_single_doc_group_unresolvable_city_is_null(self, tmp_path):
        meal = _agg_record("MEAL", {
            "transactionAmount": 88.00,
            "transactionDate": "2026-03-19",
            "vendorName": "某餐厅",
        }, path=str(tmp_path / "pdfs" / "meal.pdf"))

        matching = do_all_matching([meal])
        agg = build_aggregation(matching, [meal])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[meal],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        meal_groups = [g for g in payload["groups"] if g["category"] == "MEAL"]
        assert meal_groups[0]["locationCity"] is None

    def test_orphans_and_unparsed_have_no_location_city_key(self, tmp_path):
        orphan_inv = _agg_record("HOTEL_INVOICE", {
            "transactionAmount": 500.00,
            "transactionDate": "2026-03-19",
            "vendorTaxId": "913202MA1XXXXXXXXX",
        }, path=str(tmp_path / "pdfs" / "orphan.pdf"))
        # UNPARSED record (ocr=None) flows into matching_result["unparsed"]
        unparsed = _agg_record("UNPARSED", None,
                               path=str(tmp_path / "pdfs" / "broken.pdf"))

        matching = do_all_matching([orphan_inv, unparsed])
        agg = build_aggregation(matching, [orphan_inv, unparsed])
        out = tmp_path / "expense_data.json"
        write_expense_data_json(
            str(out), matching_result=matching, valid_records=[orphan_inv, unparsed],
            aggregation=agg, data_source="gmail",
            date_range=("2026/01/01", "2026/04/01"),
            generator_tag="gmail-invoice-downloader@test", batch_dir=str(tmp_path),
        )
        payload = json.loads(out.read_text())
        assert len(payload["orphans"]) == 1
        assert "locationCity" not in payload["orphans"][0]
        assert len(payload["unparsed"]) == 1
        assert "locationCity" not in payload["unparsed"][0]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: FAIL — schema version assertions fail (still "1.0" in source), and `KeyError: 'locationCity'` in the new tests.

- [ ] **Step 3: Implement the writer changes**

In `scripts/expense_data_writer.py`, add an import near the top (after the existing imports, before `SCHEMA_VERSION`):

```python
from core.location_city import extract_location_city
```

Change:
```python
SCHEMA_VERSION = "1.0"
```
to:
```python
SCHEMA_VERSION = "1.1"
```

**Schema-string consistency sweep** — the constant is not the only place that says "1.0"; leaving these stale makes the writer's own docstring contradict its constant. Update all of the following (verified locations; use Read first, exact wording may shift a line or two):

- `scripts/expense_data_writer.py:1` — module docstring first line `"""Schema v1.0 expense_data.json writer.` → `"""Schema v1.1 expense_data.json writer.`
- `scripts/expense_data_writer.py:9` — `* schema_version "1.0" is a stable promise. Breaking changes bump major.` → `* schema_version "1.1" (v1.0 + groups[].locationCity). Additive changes bump minor; breaking changes bump major.`
- `scripts/expense_data_writer.py:354` — `"""Write a schema v1.0 expense_data.json to ``path``.` → `"""Write a schema v1.1 expense_data.json to ``path``.`
- `scripts/download-invoices.py:1461` and `:2475` — both `# --- Step 9.-1: expense_data.json (machine-readable, schema v1.0) ---` comments → `schema v1.1`
- `tests/test_expense_data_writer.py:1` — file docstring `— schema v1.0 JSON writer.` → `— schema v1.1 JSON writer.`

Historical mentions in `docs/plans/` / `docs/brainstorms/` are lineage — do NOT touch them.

In `_hotel_groups`, after the existing `remark_flags = ...` line and before the `groups.append({...})` call, add (folio first: locationCity means the actual stay location, and the folio's city is where the hotel is; the invoice tax id is the billing entity's registered address — fallback only):

```python
        location_city = extract_location_city(fol_ocr, "HOTEL_FOLIO") or extract_location_city(inv_ocr, "HOTEL_INVOICE")
```

Then add the key to the appended dict (inside the existing `groups.append({...})` call, alongside the other top-level keys such as `"category"`, `"date"`):

```python
            "locationCity": location_city,
```

In `_ridehailing_groups`, after the existing `remark_flags = ...` line and before `groups.append({...})`, add:

```python
        location_city = extract_location_city(rec_ocr, "RIDEHAILING_RECEIPT") or extract_location_city(inv_ocr, "RIDEHAILING_INVOICE")
```

Add the same key to its `groups.append({...})` dict:

```python
            "locationCity": location_city,
```

In `_single_doc_groups`, after the existing `confidence = ...` / `if category == "UNKNOWN" or ocr == {}: ...` block and before `groups.append({...})`, add:

```python
            location_city = extract_location_city(ocr, category)
```

Add the same key to its `groups.append({...})` dict:

```python
                "locationCity": location_city,
```

Do **not** touch `_orphans` or `_unparsed` — they must not gain this key. Do **not** add any mealType logic — that moved to the Concur Skill (see the scope-change note at the top of this plan).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_expense_data_writer.py -v`
Expected: All tests PASS, including the pre-existing `TestHotelPairGroup` / `TestRideHailingPairGroup` tests (unaffected by the new key) and the new `TestLocationCityField` class.

- [ ] **Step 5: Run the full test suite to check for regressions**

Run: `python3 -m pytest tests/ -q` (from the repo root of the checkout you are editing — do NOT cd to another checkout)
Expected: All tests PASS (384 before this feature; CLAUDE.md's "195 tests" line is stale). If any other test asserts `schema_version == "1.0"` for expense_data.json specifically (not missing.json), it needs the same `"1.1"` update — check the failure output carefully; do NOT touch missing.json assertions. Known other expense_data.json consumers that do NOT assert schema_version (no change needed): `tests/test_local_input_dir.py:261` (asserts `data_source` only), `tests/test_agent_contract.py:1666` (asserts existence only).

- [ ] **Step 6: Commit**

```bash
git add scripts/expense_data_writer.py scripts/download-invoices.py tests/test_expense_data_writer.py
# Secret scan (mandatory, see Global Constraints) — expect NO output; if anything matches, STOP and report
git diff --cached | grep -nEi 'AKIA|ASIA|aws_(access|secret)|ghp_|gho_|sk-[A-Za-z0-9]|xox[bp]-|Bearer |BEGIN (RSA|OPENSSH|EC) PRIVATE KEY|password\s*=|passwd|api[_-]?key\s*[:=]' || echo "secret scan clean"
git commit -m "feat(expense-data): add locationCity to groups, bump schema to 1.1"
```

---

## Task 4: Documentation updates

**Files:**
- Modify: `scripts/core/__init__.py`
- Modify: `SKILL.md`

**Interfaces:**
- Consumes: nothing (docs-only task).
- Produces: nothing consumed by later tasks — this is the final task.

Note: `CLAUDE.md`'s "Don't re-add during future snapshot sync" line about `detect_meal_type` needs **no change** — mealType moved out of this repo entirely (see the scope-change note at the top), so the v5.3 removal decision stands as written.

- [ ] **Step 1: Update `scripts/core/__init__.py` Modifications list**

Read the file first to get exact current content, then use Edit to insert a new bullet after the existing `classify.py` bullet (the one about `detect_meal_type` removal, around line 10-12):

Old:
```
- classify.py: removed detect_meal_type random assignment + COFFEE_KEYWORDS
  (gmail-invoice-downloader v5.3 — all meals classified as MEAL, no random
  early/mid/late assignment)
```

New:
```
- classify.py: removed detect_meal_type random assignment + COFFEE_KEYWORDS
  (gmail-invoice-downloader v5.3 — all meals classified as MEAL, no random
  early/mid/late assignment)
- location_city.py (new, 2026-07, NOT from upstream): locationCity computation
  for expense_data.json schema v1.1. Static pinyin/province tables +
  deterministic Chinese-city -> "Pinyin, Province" conversion. No default-
  city fallback (returns None when unresolvable).
```

- [ ] **Step 2: Update `SKILL.md`'s expense_data.json description**

Read `SKILL.md` around line 308, then find and replace:

Old:
```
4. **`expense_data.json`**（schema v1.0，机读入口）：供 quick-reimbursement-helper 等下游消费者使用；包含已配对 groups、orphans、unparsed 与 summary 聚合
```

New:
```
4. **`expense_data.json`**（schema v1.1，机读入口）：供 quick-reimbursement-helper 等下游消费者使用；包含已配对 groups（每条含 `locationCity`，如 `"Wuxi, Jiangsu"`，城市不明时为 null）、orphans、unparsed 与 summary 聚合
```

- [ ] **Step 3: Run the full test suite one more time**

Run: `python3 -m pytest tests/ -q` (from the repo root of the checkout you are editing — do NOT cd to another checkout)
Expected: All tests PASS (docs-only changes shouldn't affect test outcomes, but confirms nothing broke).

- [ ] **Step 4: Commit**

```bash
git add scripts/core/__init__.py SKILL.md
# Secret scan (mandatory, see Global Constraints) — expect NO output; if anything matches, STOP and report
git diff --cached | grep -nEi 'AKIA|ASIA|aws_(access|secret)|ghp_|gho_|sk-[A-Za-z0-9]|xox[bp]-|Bearer |BEGIN (RSA|OPENSSH|EC) PRIVATE KEY|password\s*=|passwd|api[_-]?key\s*[:=]' || echo "secret scan clean"
git commit -m "docs: document locationCity addition and schema 1.1"
```

---

## Self-Review Notes (for the plan author, already applied above)

- **Spec coverage:** All locationCity decision points from the design spec are implemented: null-on-unknown (Tasks 1-2), municipality format (Task 1), station resolution via prefix+alias not full table (Task 2), static-table approach (Tasks 1-2, no new deps), county-level city -> null (Task 1 test), actual-consumption-place semantics with folio-first hotel priority (spec decision #7, Task 3), English reverse index with collision refusal (spec decision #8, Task 2). Separator `", "` and AR romanization (Guangxi/Xizang/Xinjiang/Nei Mongol/Ningxia) are baked into Task 1's tables and tests. mealType is explicitly out of scope (decision #6 in the spec; handoff doc `docs/handoff/2026-07-14-meal-type-for-concur-skill.md`).
- **Placeholder scan:** No TBD/TODO; every step has complete, runnable code.
- **Type consistency:** `extract_location_city(ocr: Dict, category: str) -> Optional[str]` signature is identical wherever referenced (Task 2 definition, Task 3 call sites).
- **Gap fill correction applied:** `CITY_PINYIN` in Task 1 includes the 5 duplicate-pinyin cities the design spec flagged (台州 vs 泰州, 抚州 vs 福州, 宜春 vs 伊春, 榆林 vs 玉林, 宿州 vs 苏州) — all present as separate dict entries with correct distinct Chinese keys, verified against `CITY_CODE_MAPPING`'s full key set (307/307) via the completeness tests.
- **2026-07-14 adversarial review (Codex) fixes folded in:** English reverse index (finding #1, JIAXING/Nantong now resolve; colliding pinyin refuses), folio-first hotel semantics (finding #2), secret-scan step in every commit block (finding #3), schema-string consistency sweep incl. writer docstrings + download-invoices comments + test docstring (finding #4), station-name normalization strip+去站 with variant tests (finding #5), real unparsed fixture in the orphans/unparsed exclusion test (finding #7), ~67 spot-check value assertions incl. all 5 collision pairs (finding #9). Findings #6 and #8 became moot when mealType was descoped. All new logic re-verified by simulation against the real `core.location` functions before being written into this plan.
