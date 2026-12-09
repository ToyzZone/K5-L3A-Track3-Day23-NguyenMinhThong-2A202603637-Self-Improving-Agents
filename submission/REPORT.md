# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | `mock` cho mọi lượt (dev, propose, val theo cặp, smoke). Nhãn model trong trace là `qwen/qwen3-coder-30b-a3b-instruct`, nhưng không gọi API thật nên chi phí 0 USD. Lý do: phần core được chấm ở mock và tôi không dùng key. |
| Lý do chọn ngưỡng trước val | Chốt ở CP2, trước khi có ứng viên và trước mọi lượt val, chỉ dựa trên cỡ mẫu 40 cặp. `min_net_gain` = 4 (b − c ≥ 4, tức +10 pp): thấp hơn thì một hai bài lệch cũng đủ ACCEPT. `max_broken` = 2: chấp nhận tối đa 5 % bài bị làm hỏng nếu tăng ròng đủ lớn. `max_protected_broken` = 0, `max_critical` = 0, `smoke_required` = 3 là mức cố định. `max_token_increase_pct` = 20: chặn kiểu "cải thiện" bằng nhồi context. `require_significance` = false, `alpha` = 0,10: với 40 cặp, McNemar exact cần b ≥ 5 và c = 0 mới có p ≤ 0,10, nên kiểm định thiếu lực; vẫn báo p và CI 90 % để đọc độ chắc chắn. |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không dùng `example_v1` (`used_example: false`), không sửa tay ứng viên (`edited_by_human: false`). Trước khi khóa, tôi thử 2 cách viết lesson cho cùng cụm `chunk:edge_empty` trên **dev** trong một bản sao workspace (không đụng ledger và lock thật). Cách 1 ("Chunking must keep the final partial batch and reject empty input and nonpositive size.") cho dev 11/20. Cách 2, câu đang nộp, cho dev 12/20. Tôi chọn cách 2. Val chỉ chạy một lần, sau commit CP3. Tôi đã kiểm bằng script rằng câu nộp không trùng câu nào trong `example_v1` (script chỉ in True/False, không mở nội dung tệp mẫu). |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | e0a096f5bab1e37e7cbc4950bf66c7cfbdc3249bc5139ec5838e10953877f2de |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 10 pp |
| Dự đoán Δtoken | 6 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 16 / 8 / 4 / 12 |
| Hồi quy protected | 1 |
| Δpass | 10,00 pp |
| McNemar exact p | 0,3877 |
| Khoảng tin cậy 90 % | -5,00 đến 25,00 pp |
| Δtoken | 6,01 % |
| Quyết định | REJECT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Chỉ thêm một câu: "When dividing items into batches, keep the final partial batch and reject empty input and a nonpositive size." Bằng chứng: `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf`. Cả ba có `issue.md` ghi "Divide items into batches and keep the final partial batch. Reject empty input and nonpositive size." Trong trace v0-dev, cả ba qua suite `visible` nhưng trượt suite `evaluator` với tag `edge_empty`. Test visible chỉ kiểm ca được báo (`[3, 1, 4], 2 -> [[3, 1], [4]]`), nên v0 sửa lô cuối mà bỏ vế "Reject…". Prompt v0 đã có một dòng hợp đồng riêng cho paginate, parse_ts, round_money, normalize_name và merge_config, nhưng không có dòng nào cho chunk. Câu thêm vào dùng lại đúng từ của issue dev và theo cùng kiểu viết đó. |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | **REJECT**, `gate` thoát mã 1, chạy lại hai lần ra cùng JSON. Hai ngưỡng bị vi phạm: (1) c = 4 > `max_broken` = 2; (2) c_protected = 1 > `max_protected_broken` = 0 (`val-normalize-name-3840694b19`). Các ngưỡng còn lại đạt: b − c = 4 bằng đúng `min_net_gain` = 4 (dấu bằng được chấp nhận), critical = 0 ≤ 0, Δtoken = 6,01 % ≤ 20 %. `require_significance` = false nên p = 0,3877 chỉ được báo, không dùng để quyết định. Gate REJECT nên tôi không release: chạy thử `release --approve` bị chặn (mã 2, "Gate chưa ACCEPT"), `ACTIVE` vẫn là v0. |
| Δpass và Δtoken: dự đoán so với đo thật | Δpass: dự đoán +10 pp, đo được +10,00 pp (v0 20/40 → v1 24/40). Δtoken: dự đoán +6 %, đo được +6,01 % (466,55 → 494,58 token mỗi tác vụ). Con số tổng khớp, nhưng thành phần thì không như tôi nghĩ. Tôi dự đoán mức tăng đến từ chunk và gần như không có hồi quy, vì ở dev chỉ 3 bài chunk đổi (12/20, c = 0). Thực tế chunk góp đúng +4 như kỳ vọng, còn các họ khác đổi 4 lên, 4 xuống. Khớp ở con số ròng vì hai chiều đó tình cờ bù nhau, không phải vì mô hình dự đoán đúng. Δtoken khớp vì câu thêm vào có độ dài cố định (~34 token prompt mỗi tác vụ) và lượng completion tăng thêm ở chunk (49 → 63) đã thấy ở dev. |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | **b = 8.** Đúng mục tiêu: chunk/`edge_empty` 4 bài (`val-chunk-09ac7d7dec`, `-3877a78313`, `-89d0ae5397` protected, `-aca6163b3d`), completion tăng 49 → 63 token, khớp việc thêm nhánh kiểm đầu vào. Ngoài mục tiêu: merge_config/`edge_none` `ab1d9cd77f`, normalize_name/`edge_unicode` `9e8f1ddaab`, parse_ts/`edge_tz` `8ddd7cdd5c`, round_money/`edge_rounding` `a9c0827bec`. **c = 4**, đều ngoài mục tiêu: merge_config/`edge_none` `42f448b180` và `70676c0963`, normalize_name/`edge_unicode` `3840694b19` (protected), paginate/`edge_bounds` `cc75e65985`. Lesson không nhắc các họ này, nhưng completion token của chúng đổi (ví dụ paginate 55 → 44, merge_config 95 → 90). Tức câu trả lời của model đổi chỉ vì system prompt đổi. Đây là suy luận từ trace: một thay đổi prompt kéo theo khoảng ±4 flip ngoài mục tiêu, nên c không phản ánh nội dung lesson. Bài chunk còn trượt `val-chunk-0cb759c88b` vẫn ra 49 completion token như v0, nghĩa là model không áp dụng lesson ở bài đó. |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | 40 cặp, mỗi họ chỉ 5 bài. b − c = 4 nằm đúng ngưỡng, CI 90 % là [−5; 25] pp (chứa 0), p = 0,39: val không đủ để nói v1 tốt hơn v0. Thiên lệch khi chọn: cách viết lesson được chọn trong 2 phương án theo điểm dev, nên +15 pp ở dev là ước lượng lạc quan. Cụm mục tiêu được chọn từ 3 cụm cùng cỡ bằng quy tắc lấy cụm đứng đầu. Val chỉ chạy một lần nên không có thiên lệch chọn trên val, nhưng dev đã không lộ ra hồi quy ngoài mục tiêu (dev c = 0, val c = 4). Ở mock, kết quả tất định, nên chạy lại cùng cặp không đo được nhiễu; nhiễu ở đây đến từ việc prompt đổi, không phải từ việc lấy mẫu. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | CHƯA ĐO. Giảng viên đo held-out sau freeze (`results/FREEZE.json`, ACTIVE = v0, commit `0cbc9f2`) trên cả v0 và ứng viên đã khóa. |
| Bước tiếp theo và cách kiểm chứng | Giữ v0. Không nới `max_broken` sau khi đã thấy kết quả. (1) Đo mức nhiễu do đổi prompt trước khi đề xuất tiếp: trên dev hoặc `val_b` (không dùng lại val), chạy một bản sửa prompt trung tính (viết lại một câu, không thêm nội dung) và đếm flip ngoài mục tiêu. Nếu mức đó cũng khoảng ±4/40 thì `max_broken` = 2 sẽ chặn hầu hết các sửa đổi một dòng, và phải ghi điều này vào PREREG của vòng sau trước khi có ứng viên. (2) Giữ lesson chunk vì nó sửa đúng 4/5 bài mục tiêu, và kiểm lại trên `val_b` xem các hồi quy merge_config và normalize_name có lặp lại không. Nếu không lặp lại thì đó là nhiễu, nếu lặp lại thì lesson có tác dụng phụ thật. (3) Vòng sau lặp lại quy trình: PREREG mới khóa trước, một ứng viên, một lần val. |
