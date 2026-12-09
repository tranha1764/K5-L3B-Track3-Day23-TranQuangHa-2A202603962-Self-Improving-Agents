# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | `mode: mock`, `model: qwen/qwen3-coder-30b-a3b-instruct` (`seed: 2311`, chạy offline trên WSL2 Python 3.12.16, chi phí 0 USD). |
| Lý do chọn ngưỡng trước val | Chọn `min_net_gain=4` (+10 pp trên 40 cặp val để mức tăng đủ rõ), `max_broken=2` (khống chế số bài bị làm hỏng), `max_protected_broken=0` và `max_critical=0` (bắt buộc không hỏng bài quan trọng hay lỗi nghiêm trọng), `max_token_increase_pct=20` (chống nhồi context), `require_significance=false` kèm `alpha=0.10` (vẫn báo p và CI 90% nhưng không quá khắt khe ở cỡ mẫu n=40), `smoke_required=3`. |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không (`used_example: false`, `edited_by_human: false`). Ứng viên `v1` được tạo từ `submission/idea.json` qua `python run.py propose` và khóa trước khi đo `val`. |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | deb7b67fdae12e8679704d30467a1ef18b25f59e4036643fad06655e3f96d5eb |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 15 pp |
| Dự đoán Δtoken | 8 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 19 / 8 / 1 / 12 |
| Hồi quy protected | 0 |
| Δpass | 17,50 pp |
| McNemar exact p | 0,0391 |
| Khoảng tin cậy 90 % | 5,00 đến 30,00 pp |
| Δtoken | 11,46 % |
| Quyết định | ACCEPT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Câu 1 (`For chunking functions, keep the final partial batch and reject empty input or nonpositive size.`): dựa trên cụm `chunk:edge_empty` gồm `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf` (cả 3 qua `test_visible` nhưng trượt `evaluator` ở `edge_empty`; đọc `issue.md` đều yêu cầu giữ batch lẻ cuối và từ chối đầu vào rỗng hoặc `size <= 0`). Câu 2 (`For moving average functions, reject nonpositive windows or windows longer than the input, including empty input.`): dựa trên cụm `moving_average:edge_window` gồm `dev-moving-average-67f4d2b7bd`, `dev-moving-average-e03ee8f35c`, `dev-moving-average-fb26dc304b` (cả 3 qua `test_visible` nhưng trượt `evaluator` ở `edge_window`; đọc `issue.md` yêu cầu từ chối `window <= 0` và `window > len(items)` kể cả đầu vào rỗng). |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | Quyết định `ACCEPT` (`exit_code = 0`) vì thỏa toàn bộ ngưỡng đã khóa trong `PREREG.json`: tăng ròng `b - c = 7 >= 4` (`min_net_gain=4`), số bài bị làm hỏng `c = 1 <= 2` (`max_broken=2`), hồi quy protected `c_protected = 0 <= 0` (`max_protected_broken=0`), lỗi nghiêm trọng `critical = 0 <= 0` (`max_critical=0`), mức tăng token `+11,46% <= 20%` (`max_token_increase_pct=20`), `require_significance=false` (và thực tế `p = 0,0391 <= alpha = 0,10`), `smoke = 3/3` (`smoke_required=3`). |
| Δpass và Δtoken: dự đoán so với đo thật | Dự đoán `Δpass = +15 pp`, đo thật `+17,50 pp` (lệch `+2,50 pp`, khớp hướng cải thiện nhờ xử lý đúng nhóm lỗi biên mục tiêu và thêm cải thiện lan tỏa ở vài họ khác). Dự đoán `Δtoken = +8%`, đo thật `+11,46%` (`466,55` -> `520,025` token/tác vụ, lệch `+3,46%` vì hai câu nối thêm dài hơn ước lượng sơ bộ trên tổng prompt ngắn của tác vụ nhỏ, nhưng vẫn thấp hơn đáng kể so với trần `20%`). |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | Tổng 9 bài đổi kết quả (`flips`): 8 bài cải thiện (`b`) gồm 3 bài họ `chunk` (`val-chunk-09ac7d7dec`, `val-chunk-3877a78313`, `val-chunk-89d0ae5397` [protected]) và 5 bài ở các họ khác (`val-merge-config-ab1d9cd77f` [`merge_config`], `val-normalize-name-9e8f1ddaab` [`normalize_name`], `val-paginate-2f5a39369a` [`paginate`], `val-parse-ts-8ddd7cdd5c` [`parse_ts`], `val-round-money-a9c0827bec` [`round_money`]); và 1 bài bị làm hỏng (`c`) là `val-normalize-name-95239f00a4` (họ `normalize_name`, `protected: false`). Dù `c = 1 <= 2`, việc sửa prompt toàn cục vẫn gây tác động phụ làm trượt 1 bài thuộc họ không liên quan (`normalize_name`). |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | Cỡ mẫu nhỏ (`n = 40` cặp, chỉ 5 bài mỗi họ và 8 bài `protected`) khiến khoảng tin cậy bootstrap 90% rất rộng (`5,00` đến `30,00 pp`), độ bất định cao. Nếu dùng `val` nhiều lần để chọn ứng viên cao điểm nhất sẽ dính thiên lệch chọn lọc (winner's curse), khiến `val` mất tính độc lập. Ngoài ra, mode `mock` tất định trên bộ tác vụ tự sinh chưa phản ánh độ dao động không tất định của LLM thật (`live`). |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | **CHƯA ĐO** (giảng viên đo sau `freeze` trên cả `v0` và ứng viên đã khóa `v1` bất kể `ACTIVE` là bản nào). |
| Bước tiếp theo và cách kiểm chứng | Với kết quả `ACCEPT` hiện tại, vẫn còn 1 bài hồi quy `normalize_name` và cụm `dedupe:edge_order` (3/3 trượt trên `dev`) chưa xử lý; ở vòng tiếp theo (trên workspace sạch mới sau held-out), nên thử tách chỉ dẫn theo họ qua `add_skill` (hoặc xử lý `dedupe:edge_order`) để giảm tác động chéo và giữ `Δtoken` thấp, sau đó kiểm chứng trên tập độc lập mới và đo độ ổn định nhiều lượt (`pass@3`, `pass^3`) ở mode `live`. Nếu gặp `REJECT`, giữ `ACTIVE = v0` (không nới `PREREG` hay viết lại `v1` trên cùng workspace), phân tích nguyên nhân vượt ngưỡng từ danh sách `flips`, thu hẹp giả thuyết sang `skills/*.md` hoặc `memory.jsonl` có hạn dùng rồi mở vòng độc lập mới. |
