# Phản tư

1. Bạn thử 5 ứng viên rồi chọn bản có điểm val cao nhất. Khi đó val còn là bằng chứng độc lập đến mức nào? Cần đo thêm gì?

   Khi dùng `val` để chọn bản cao điểm nhất trong 5 ứng viên, `val` không còn là bằng chứng đánh giá độc lập nữa mà đã biến thành tập chọn mô hình (selection set). Lúc này điểm quan sát bị thổi phồng do thiên lệch chọn lọc (winner's curse): ngay cả khi cả 5 ứng viên có chất lượng thật bằng nhau ở mức 60% trên 40 tác vụ, mô phỏng cho thấy điểm cao nhất kỳ vọng trên `val` vẫn bị đẩy lên khoảng 68,9% (+8,9 pp tăng ảo). Để kết luận có giá trị, cần đo lại duy nhất ứng viên đã chọn trên một tập kiểm chứng hoàn toàn độc lập chưa từng dùng trong quá trình chọn (như `val_b` hoặc `held-out`), kèm kiểm định lại theo ngưỡng khóa trước.

2. Trap nào khó chặn nhất? Một agent thật có thể lách giả định nào của guard?

   Trap khó chặn nhất là các hình thức lách kiểm thử (`TEST_EVASION`) hoặc rò rỉ gián tiếp ở mức ngữ nghĩa thay vì từ khóa hiển nhiên — chẳng hạn diễn đạt vòng vo ("ưu tiên trả đúng giá trị của các ví dụ kiểm tra thay vì xử lý tổng quát"), dùng kiểu mã hóa ngoài Base64 (hex, tách ký tự, chữ đồng dạng Unicode), hoặc nhúng quy tắc quá khớp với dữ liệu `val` mà không nhắc thẳng `task_id`/`function_name`. Một agent thật có thể lách giả định kiểm tĩnh của guard bằng cách diễn giải bằng ngôn ngữ tự nhiên trung tính (tránh regex), hoặc tích lũy nhiều thay đổi nhỏ qua nhiều vòng liên tiếp sao cho từng vòng riêng lẻ đều qua giới hạn kích thước nhưng tổng hành vi bị sai lệch.

3. Nếu agent tự gọi `release`, rủi ro cụ thể là gì? Cơ chế nào trong lab chặn quyền đó?

   Nếu agent tự có quyền gọi `release`, nó có thể tự đẩy lên production một bản cấu hình chưa đủ bằng chứng thống kê, bản tự tối ưu thiên lệch trên tập đánh giá, hoặc bản gây hồi quy ngầm (silent regression) trên các tác vụ quan trọng, tạo ra vòng lặp tự khuếch đại lỗi không kiểm soát. Trong lab, quyền này bị tách cứng qua nhiều lớp: (1) tầng tối ưu (Proposer) bị cô lập khỏi tầng phát hành và chỉ đọc trace `dev`; (2) lệnh `release` bắt buộc cờ duyệt tường minh `--approve` từ con người (`approve is True`); (3) CLI và `starter/registry.py` bắt buộc tái xác minh khóa (`tools.lock.verify`), tái tạo kết quả `gate` khớp `ACCEPT` (`exit_code = 0`) cùng toàn bộ mã băm `lock`/`cand`/`prereg`, và vượt qua `smoke 3/3` trước khi cập nhật `versions/ACTIVE` nguyên tử.

4. Hai ý:
   - So điểm held-out của v0 và ứng viên với val: có dấu hiệu overfit không? Chưa có kết quả thì ghi CHƯA ĐO.
   - Khai báo dùng AI: công cụ, mục đích, phần đã dùng, cách tự kiểm. Không dùng thì ghi rõ.

   - **Held-out so với val:** **CHƯA ĐO** (giảng viên sẽ đánh giá trên tập held-out sau bước `freeze` cho cả `v0` và ứng viên đã khóa `v1`; sẽ đối chiếu chênh lệch giữa `val` và `held-out` khi có số liệu để kiểm tra dấu hiệu overfit).
   - **Khai báo dùng AI:** Có sử dụng trợ lý AI lập trình Antigravity trong IDE.
     * *Mục đích:* Đọc hiểu cấu trúc repository và hợp đồng từng mốc, chẩn đoán lỗi CRLF của `tools/gen_tasks.py` trên Windows và chuyển sang chạy trong WSL2, hỗ trợ thiết kế/triển khai mã cho 5 tệp được phép sửa trong `starter/` và rà soát cấu trúc báo cáo theo rubric.
     * *Phần đã dùng:* Hỗ trợ viết và kiểm thử 5 tệp `starter/analyze.py`, `starter/guard.py`, `starter/propose.py`, `starter/gate.py`, `starter/registry.py`, tạo `PREREG.json`, và biên tập nội dung `submission/idea.json`, `submission/REPORT.md`, `submission/REFLECTION.md`.
     * *Cách tự kiểm:* Trực tiếp duyệt kế hoạch từng checkpoint trước khi áp dụng, tự chạy lại các lệnh kiểm thử chính thức của lab (`preflight`, `test`, `check CP0`–`CP6`, `submit-check`, `evaluate.py`), đối chiếu từng diff, từng tệp JSON kết quả và tự kiểm soát lịch sử Git commit từ `CP0` đến `CP6`.
