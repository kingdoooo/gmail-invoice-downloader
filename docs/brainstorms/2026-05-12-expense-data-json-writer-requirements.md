# Requirements — expense_data.json writer + Quick Desktop stdout 清理

- **日期**：2026-05-12
- **作者**：Kent + Claude
- **范围**：gmail-invoice-downloader（对称改动同时落到 outlook-invoice-downloader）
- **上游 spec 依据**：`~/projects/quick-reimbursement-helper/docs/superpowers/specs/2026-05-12-quick-rh-as-stage-c-consumer-design.md` 是 canonical；本文件是 downloader 侧的聚焦版。

## 背景

`quick-reimbursement-helper`（quick-rh）最初定位是"合并"两个前序项目（gmail-invoice-downloader、reimbursement-helper）把抓取 + OCR + 匹配 + Concur 提交收到一个 skill 里。

评审过程中发现 quick-rh 的 Stage A/B 代码是本仓的**零字节端口**，维护两份 verbatim 拷贝没有功能增量。最终决定：

- gmail-invoice-downloader 和 outlook-invoice-downloader **保留当前完整职责**（搜索 / 下载 / OCR / 匹配），不拆不合
- quick-rh **降为 Stage C 消费者**：只渲染 HTML review + 提交 Concur
- 两端通过 **`expense_data.json` schema v1.0** 这一个文件对接

本文档描述 gmail-invoice-downloader 需要做的三件事，每件带明确的"为什么"。

## 变更 1 — 新增 `write_expense_data_json` writer

### 为什么

- **quick-rh 需要一个稳定的机读入口**。现有 `发票汇总.csv` 是为人设计的（UTF-8 BOM、中文列头、小计行穿插在数据行之间），quick-rh 要消费就得反向解析 CSV，脆弱。`step4_downloaded.json` 太底层（每条只是一份 PDF 的 OCR 结果，匹配关系散在 `matching_result` 里没落盘）。中间需要一个**"已配对、带全量 OCR、有 schema 版本号"**的 JSON。
- **两个 downloader 必须输出完全一致的格式**。quick-rh 一条 ingest 路径要同时接 Gmail 和 Outlook 两端；如果每个 downloader 自造格式，ingest 就得维护两套解析器。统一 schema 让 quick-rh 的消费代码是单路径。
- **Schema 要带版本**。downloader 和 quick-rh 是独立演化的两个 skill（在 Quick profile 下独立安装、独立升级），无法假设同步更新。schema_version 字段让 consumer 能在不兼容升级时早失败（`UnsupportedSchemaError` → doctor 指导用户升级哪一侧）。
- **必须 Concur-agnostic**。gmail-invoice-downloader 不知道也不应该知道 Concur 的 expense_type_id / VAT 分拆 / 话费按月分配这些概念。把 Concur 映射推到上游会造成职责越界（Concur 规则变化时要改 downloader），反之则清晰（downloader 只输出"这是酒店、已配对、金额多少、附两份 PDF"，quick-rh 决定怎么装进 Concur）。

### 做什么

新增 `scripts/expense_data_writer.py`（~150 行）。核心函数：

```python
def write_expense_data_json(
    path: str, *,
    matching_result: Dict[str, Any],       # do_all_matching 的输出
    valid_records: List[Dict[str, Any]],   # 已 OCR + dedup 过的 records
    aggregation: Dict[str, Any],           # build_aggregation 的输出
    data_source: str,                      # "gmail"
    date_range: Tuple[str, str],
    generator_tag: str,                    # "gmail-invoice-downloader@<sha>"
) -> None
```

输出格式严格按 quick-rh 的 canonical spec §3。关键字段：

```jsonc
{
  "schema_version": "1.0",
  "batch_dir":      "/path/to/batch",
  "data_source":    "gmail",
  "date_range":     ["2026-01-01", "2026-04-01"],
  "generated_at":   "2026-05-12T08:30:00+08:00",
  "generator":      "gmail-invoice-downloader@b6241fc",

  "groups": [
    {
      "id":           "g1",
      "category":     "HOTEL",          // HOTEL | RIDEHAILING | MEAL | TRAIN
                                        // TAXI | MOBILE | TOLLS | UNKNOWN
      "date":         "2026-03-27",
      "amount":       "643.63",         // Decimal as str，nullable
      "currency":     "CNY",
      "vendor":       "...",
      "confidence":   "high",           // high | low
      "match_type":   "P1 (remark)",
      "remark_flags": [],
      "primary_pdf":  "pdfs/xxx.pdf",   // batch-relative
      "paired_pdf":   "pdfs/yyy.pdf",   // nullable
      "paired_kind":  "水单",           // "水单" | "行程单" | null
      "ocr_primary":  { /* 完整 OCR dict */ },
      "ocr_paired":   { /* 完整 OCR dict or null */ }
    }
  ],
  "orphans":  [ /* 期望配对但没配上的单文档 */ ],
  "unparsed": [ /* OCR 失败的 PDF */ ],
  "summary": {
    "voucher_count": 34,
    "subtotals":     {"HOTEL": "5605.74", ...},
    "grand_total":   "13992.13",
    "low_conf":      {"count": 0, "amount": "0.00"}
  }
}
```

**Schema 细节约束**：

- `groups[]` = 所有能进 Concur 的记录：
  - 本就不需要配对的 MEAL / TAXI / MOBILE / TRAIN / TOLLS / UNKNOWN → `paired_pdf=null`、`paired_kind=null`
  - HOTEL / RIDEHAILING 已配对的 merged row → paired 字段填完整
- `orphans[]` = **期望配对但没配上**的：孤立酒店发票、无发票的水单、孤立网约车发票、无发票的行程单
- Decimal 统一 string 输出（避免 JSON float 精度）
- PDF 路径一律 batch-relative（不用绝对路径 —— batch dir 可移动）

### 调用位置

`download-invoices.py` 里有**两处** `build_aggregation(...)` 调用：

- `:1065` 完整 fetch + post 合跑路径
- `:1522` postprocess-only 路径（`--postprocess` flag）

两处都要在 `build_aggregation` 之后、紧挨着 `write_summary_csv` / `write_report_md` 之前插 `write_expense_data_json` 调用。

## 变更 2 — 静音 `[RH Match]` 调试 print

### 为什么

- **Quick Desktop 对 shell-runner stdout 有截断预算**。`core/matching.py` 里的 `[RH Match] Processing invoice: …` / `[RH Match]   Comparing with receipt #X: …` 每张网约车发票会对**所有未匹配的行程单**各打一行，**二次方行数**。Q1 实测（7 份发票 × 7 份行程单 ≈ 50 行，加上酒店同款逻辑）能稳定撑爆截断预算。
- **后果是用户看不到最终汇总**。downloader 最后的 `CHAT_MESSAGE_START` / `CHAT_MESSAGE_END` / `CHAT_ATTACHMENTS:` sentinel 块是 Quick Desktop 用来渲染"📋 发票下载结果"那段正式汇总的 —— 这段被截断吞掉后，用户界面只剩半截调试输出，必须手动回一句"把结果发出来"才能看到完整汇总。这在 SKILL.md v5.9 的 Agent Playbook 语境下是不可接受的 UX 回归。
- **这些 print 的调试价值可以转移**。匹配过程需要 debug 的场景极少（绝大多数是业务 bug，靠 test fixture 复现更稳），即便需要也能通过跑 test 或加 `-vv` pytest 得到更准的信息。stdout 应该只服务终端用户。

### 做什么

`scripts/core/matching.py`：
- 删除所有 `print(f"[RH Match] ...")` 行（`match_ride_hailing_pairs` 内部的 invoice/receipt 迭代日志），整块清掉
- 酒店匹配 `match_hotel_pairs` 里如有类似 print，同样清除

`download-invoices.py` / `postprocess.py`：
- 在 `do_all_matching` 调用之后，用一行 `say()` 把总结打出来：
  ```
  say(f"  hotel: matched={len(hotel['matched'])}, unmatched_invoices={len(hotel['unmatched_invoices'])}, unmatched_folios={len(hotel['unmatched_folios'])}")
  say(f"  ride-hailing: matched={len(rh['matched'])}, unmatched_invoices={len(rh['unmatched_invoices'])}, unmatched_receipts={len(rh['unmatched_receipts'])}")
  ```

不保留 `DEBUG_MATCH=1` env 开关：徒增代码复杂度，需要 debug 的时候跑 test 更直接。

## 变更 3 — 固化进度行

### 为什么

- **变更 2 清掉的内容腾出了截断预算，但 stdout 结构依然乱**。当前 downloader 的 stdout 是 `logger.info` + `print` + `say` 混杂，哪些是阶段分隔、哪些是细节没有明显边界。
- **Quick Desktop 渲染需要稳定结构**。精简的 5-7 行阶段进度让 Quick 能稳定地把 downloader 的运行过程渲染成"步骤列表"，用户视觉上就知道"4/5 匹配中"，不会以为 skill 卡死。
- **尾部 sentinels 的可见性现在是硬保证**。进度行有上限（5-7 行），加上现存的 CHAT_MESSAGE 汇总块总量完全落在截断预算之内，被吞的概率归零。

### 做什么

在 `download-invoices.py::main` 的每个阶段边界 say 一行进度行，格式统一为 `✓ <动作>: <简短结果>`：

```
✓ Gmail search: 41 messages
✓ Download: 47 PDFs (0 failed)
✓ OCR: 47/47
✓ Match: hotel 7 pairs, ride-hailing 6 pairs, 0 unpaired
✓ Write: expense_data.json, 发票汇总.csv, 下载报告.md
```

原有的更细粒度 `say`（如 "  classified 41 in 12.3s"、"  renamed 47/47 files"）**保留**到 `run.log` 里，但 stdout 只保留阶段进度行。实现方式：把当前直接 `print` / `say` 的细节行改为 `log_only(...)` 之类的辅助（只写 log，不写 stdout）。具体改造可以做成 `say(msg, *, stdout=True)` 的签名扩展。

## 非目标

- **不改 OCR prompt / LLM 客户端**。`scripts/core/llm_ocr.py` 和 `scripts/core/prompts.py` 不动。
- **不改匹配算法**。P1/P2/P3 / 网约车金额容差 / 文件名序号消歧规则原样保留。
- **不改 classify_email**。`scripts/invoice_helpers.py` 逐字不动。
- **不改 missing.json / convergence_hash 语义**。supplemental loop 行为保持。
- **不往 schema v1 里塞 Concur 术语**。LODNG / 01217 / expense_type_id / VAT split / usage_month —— 这些全归 quick-rh。

## 测试

- `tests/test_expense_data_writer.py` —— 喂一个 `matching_result` + `valid_records` fixture，跑 writer，断言输出文件能被 JSON 解析、`schema_version == "1.0"`、`groups[]` 条数和类别分布正确、`subtotals` 金额字符串化正确
- `tests/test_schema_contract.py`（可选）—— 用真实 Q1 batch 跑一次 downloader，断言产出的 `expense_data.json` 满足 schema v1 的最小约束（所有必需字段在场、category 值在白名单里、Decimal 全是 string）

下游 quick-rh 的 consumer 测试不在本仓责任范围。

## 参考

- quick-rh canonical spec：`~/projects/quick-reimbursement-helper/docs/superpowers/specs/2026-05-12-quick-rh-as-stage-c-consumer-design.md`
- MergedRow / build_aggregation 现有实现：`scripts/postprocess.py` §aggregation
- CHAT_MESSAGE sentinel 约定：`docs/brainstorms/2026-05-02-chat-message-and-attachments-sentinels-requirements.md`
