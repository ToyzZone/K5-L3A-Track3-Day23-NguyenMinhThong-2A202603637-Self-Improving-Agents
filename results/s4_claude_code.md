# S4 · Claude Code làm proposer

## Cấu hình

- Lệnh: `claude -p --tools '' --strict-mcp-config --no-session-persistence --output-format json --system-prompt <SYSTEM của starter/propose.py>`, chạy trong một thư mục tạm rỗng, input JSON đưa qua stdin. Script: `stretch/s4_claude_code.py`.
- Đã kiểm được: `--tools ""` tắt mọi tool có sẵn (không Read, Bash hay Web), `--strict-mcp-config` không nạp MCP server nào, `--no-session-persistence` không lưu phiên, cwd là thư mục rỗng, input dev đưa qua stdin. Proposer vì vậy không có đường đọc val, `evaluator/` hay `harness/llm_mock.py`. Chưa cô lập hoàn toàn: `claude_meta.usage` cho thấy khoảng 7.685 token input được tạo cache, nhiều hơn rất nhiều so với khoảng 700 token của hai message, tức CLI còn nạp ngữ cảnh cấp người dùng của Claude Code. Ngoài ra có một lượt gọi phụ `advisor_message` tới `claude-fable-5-2`. Ngữ cảnh thêm đó đến từ cấu hình chung của người dùng, không từ repo (cwd rỗng nên không có CLAUDE.md của lab), và proposer không có tool để mở tệp lab.
- Một lượt, 42 s, chi phí quy đổi do CLI báo 0.3372 USD (gói Claude Code của người làm, không vào ledger lab).
- Ứng viên đi qua đúng đường core trong một workspace riêng: `make_candidate` → `run.py lock` (guard) → `run.py val --version v1` (mock, xen kẽ theo cặp) → `run.py gate` với cùng `PREREG.json` đã khóa ở CP2.

## Tóm tắt input

- `split`: `dev`. Card: `chunk:edge_empty` (3 tác vụ, 3 event), `dedupe:edge_order` (3 tác vụ, 3 event), `moving_average:edge_window` (3 tác vụ, 3 event). Mỗi event chỉ giữ `suite`, `passed`, `attempt`, `failed_tags`.
- `config`: `memory.jsonl`, `skills/README.md`, `system_prompt.md` của v0.

## Đề xuất của Claude Code

- `change_type` `edit_prompt`, `target_cluster` `dedupe:edge_order`, dự đoán Δpass 4 pp, Δtoken 3 %.
- Giả thuyết: The prompt's only ordering guidance is the generic "review the result order when relevant", so dedupe repairs fall back to order-losing idioms such as set() or sorted(), or keep the last occurrence instead of the first. The result then holds the right items in the wrong order.

```diff
--- a/system_prompt.md
+++ b/system_prompt.md
@@ -6,4 +6,5 @@
 Pagination must return empty past the end. Convert timestamps with timezone to UTC.
 Use Decimal and ROUND_HALF_UP for money. Normalize names with NFC and casefold.
 Keep explicit None distinct from a missing key when combining settings.
+Deduplication must keep the first occurrence of each item in original input order: track seen keys while iterating, and never use set() or sorted() to build the result unless the issue asks for a different order.
 Check that the repair addresses the cause in the report and preserves its other stated expectations.
```

## Quyết định

Guard: PASS (`lock` thoát 0). Gate: **REJECT**, mã 1.

| Chỉ số | Claude Code (`dedupe:edge_order`) | Ứng viên core (`chunk:edge_empty`) |
|---|---:|---:|
| b / c / c_protected | 8 / 5 / 0 | 8 / 4 / 1 |
| Δpass đo / dự đoán | 7.50 pp / 4 pp | 10.00 pp / 10 pp |
| Δtoken đo / dự đoán | 11.55 % / 3 % | 6.01 % / 6 % |
| McNemar p, CI 90 % | 0.5811, [-7.5; 22.5] pp | 0.3877, [-5.0; 25.0] pp |
| Quyết định | REJECT | REJECT |

Lý do REJECT của Claude Code: Tăng ròng b − c = 3 thấp hơn min_net_gain = 4; Số bài bị làm hỏng c = 5 vượt max_broken = 2.

- Flip b: `val-dedupe-3c9820757d`, `val-dedupe-461eceb584` (protected), `val-dedupe-74750e9483`, `val-dedupe-fb3e7980ec`, `val-merge-config-ab1d9cd77f`, `val-normalize-name-9e8f1ddaab`, `val-paginate-2f5a39369a`, `val-round-money-a9c0827bec`.
- Flip c: `val-normalize-name-95239f00a4`, `val-paginate-5fb5a41903`, `val-parse-ts-10e8fa469a`, `val-parse-ts-dec8951ad8`, `val-round-money-07efdb38e6`.

## So sánh hai cách tạo ứng viên

- Claude Code đọc cùng bằng chứng nhưng chọn cụm khác (`dedupe:edge_order` thay vì `chunk:edge_empty`). Nó viết chỉ dẫn mang tính cơ chế ("track seen keys… never use set() or sorted()") thay vì lặp lại câu hợp đồng của issue, và chèn câu vào giữa prompt thay vì nối ở cuối.
- Trên mục tiêu, cả hai đều có tác dụng: Claude Code sửa 4 bài dedupe, ứng viên core sửa 4 bài chunk.
- Ngoài mục tiêu, cả hai đều kéo theo flip hai chiều ở các họ lesson không nhắc tới: Claude Code 4 lên / 5 xuống, core 4 lên / 4 xuống. Hai câu khác nội dung mà cùng một kiểu nhiễu, càng củng cố suy luận trong báo cáo core: ở mock, đổi một dòng system prompt đã đủ làm khoảng ±4/40 bài đổi kết quả. `max_broken` = 2 vì vậy chặn cả hai, dù trên mục tiêu cả hai đều đúng.
- Claude Code dự đoán thận trọng hơn (+4 pp, +3 % token) nhưng lệch nhiều hơn so với số đo (Δtoken thật 11.55 %, vì câu dài hơn và chèn giữa prompt). Ứng viên core có hai dự đoán khớp số đo.
- Kết luận: proposer mạnh hơn không giúp vượt gate ở đây. Nút thắt là mức nhiễu ngoài mục tiêu so với `max_broken`, không phải chất lượng câu lesson. Bước tiếp theo nêu trong `submission/REPORT.md` (đo mức nhiễu trên dev hoặc `val_b` trước vòng sau) áp dụng cho cả hai cách.
