# Bước 15 — Màn hình "Câu hỏi phân tích" trả lời 5 câu hỏi của đề tài

> Ngày thực hiện: 10/11/2026 · Mã: [dashboard/questions.py](../../dashboard/questions.py) (mới), sửa [dashboard/app.py](../../dashboard/app.py), [dashboard/test_app.py](../../dashboard/test_app.py)
> Dữ liệu: kho `dwh` ở **batch 8** (nghiệp vụ 03/01 → 07/02/2026) · Kiểm thử: `test_app.py` 10/10 màn hình, 0 lỗi

## 1. Mục tiêu

Dashboard phải trả lời trực tiếp 5 câu hỏi phân tích đặt ra ở đầu bài:

1. Doanh thu theo tháng, danh mục, người bán và kênh bán biến động như thế nào?
2. Sản phẩm và người bán nào đóng góp nhiều nhất; voucher ảnh hưởng ra sao đến giá trị đơn hàng?
3. Sản phẩm nào bán chạy nhưng tồn kho thấp, hoặc tồn nhiều nhưng ít bán?
4. Chi phí quảng cáo so với doanh thu theo tháng và kênh ra sao?
5. Doanh thu theo hạng người bán và giá niêm yết đúng tại thời điểm bán là bao nhiêu?

Các màn hình trước (bước 13, 14) tổ chức theo nghiệp vụ (bán hàng, tồn kho, quảng cáo), nên người xem phải tự ghép để trả lời từng câu.

## 2. Đầu vào

- Kho ở batch 7: chỉ có **tháng 01/2026** và **1 dòng** `fact_ad_spend`, nên hai câu hỏi "theo tháng" chưa so sánh được gì.
- OLTP đã có dữ liệu đến 07/02 (Mock chạy lại sáng 10/11, xem bước 00); quảng cáo đa kênh (`MKT-01`) bắt đầu từ 01/02.

## 3. Phân tích trước khi làm

| Câu | Phát hiện | Quyết định |
|---|---|---|
| 1, 4 | Kho chỉ có một tháng | Nạp batch 8 (01/02 → 07/02) trước khi làm màn hình |
| 1, 4 | Tháng 02 mới có 7 ngày dữ liệu | So sánh tháng bằng **doanh thu bình quân mỗi ngày có bán hàng**; nhãn tháng ghi "(đến 07/02)" |
| 3 | Tồn kho mô phỏng rất lớn: sản phẩm ít nhất vẫn tồn 150 món; trung vị số ngày đủ hàng ≈ 15.900 ngày | Không dùng ngưỡng tuyệt đối; phân loại **tương đối** theo phân vị và ghi rõ ngưỡng trên màn hình |
| 5 | `fact.list_price` là **giá gốc** chụp trên dòng hàng lúc bán (= `products.original_price`); `fact.unit_price` là **giá bán** lúc bán, khớp `dim_product.list_price` của phiên bản SCD2 trên toàn bộ 3.419 dòng batch 7 | "Giá niêm yết lúc bán" = `fact.list_price`; giá bán tra theo phiên bản SCD2; so với phiên bản hiện hành |
| 5 | Mock không có thao tác đổi giá | Màn hình nói rõ hiện chưa có dòng nào có giá lúc bán khác giá hiện tại |
| 2 | Voucher có điều kiện đơn tối thiểu 100–200 nghìn đồng | Câu trả lời ghi rõ chênh lệch giá trị đơn là tương quan, không phải nhân quả |

## 4. Cách thực hiện

**Nạp batch 8:** `run.sh extract` → `transform --batch 8` → `load --batch 8`.

**Màn hình mới** "Câu hỏi phân tích", đặt đầu tiên (mặc định) trong chế độ Thống kê. Gồm 5 tab, mỗi tab mở đầu bằng câu hỏi và kết thúc bằng khung **Trả lời** sinh từ số liệu:

| Tab | Nguồn | Nội dung |
|---|---|---|
| ① Biến động doanh thu | `mart.v_kpi_period`, `mart.mv_sales_day_product` | 4 thẻ số (doanh thu, bình quân ngày, giá trị đơn, số đơn/ngày so với tháng trước); doanh thu tháng + bình quân ngày; chọn chiều **danh mục / người bán / kênh** → biểu đồ bình quân ngày theo tháng, bảng thay đổi giữa hai tháng, đường doanh thu theo ngày (TB 7 ngày) của 5 nhóm lớn nhất |
| ② Đóng góp và voucher | `mv_sales_day_product`, `fact_order_item`, `mv_promotion_month` | Top 10 sản phẩm, top 10 người bán (màu theo hạng); đường Pareto; so sánh **đơn có / không voucher** ở mức đơn hàng (giá trị trước giảm, AOV, trung vị); giảm giá phân bổ theo loại voucher qua bridge |
| ③ Bán chạy và tồn kho | `fact_inventory_snapshot` + `dim_product` | Chọn 14 / 30 ngày; biểu đồ phân tán lượng bán × tồn có đường ngưỡng; hai danh sách "bán chạy, tồn thấp" và "tồn nhiều, bán ít / không bán"; bảng xuất CSV |
| ④ Quảng cáo và doanh thu | `mart.v_drill_sales_ads` (drill-across, FULL OUTER JOIN) | Chi phí theo tháng × kênh; chi phí bằng bao nhiêu % doanh thu; bảng đối chiếu có cờ "có doanh thu chưa có quảng cáo" và ngược lại |
| ⑤ Hạng và giá lúc bán | `mart.mv_sales_month_seller_tier`, `dim_seller` (các phiên bản), `fact_order_item` + `dim_product` | Doanh thu theo **hạng lúc bán** so với **hạng hiện tại**; doanh thu từng phiên bản của người bán đã đổi hạng; doanh thu theo giá niêm yết lúc bán / giá bán lúc bán; doanh thu theo khung giá niêm yết (lúc bán so với hiện tại); bảng giá của các sản phẩm doanh thu cao nhất |

Ngưỡng câu 3: **bán chạy** = top 10% lượng bán của các sản phẩm có bán; **tồn thấp** = nửa dưới về tồn; **tồn nhiều** = top 20% về tồn; **bán ít** = có bán nhưng không quá trung vị lượng bán.

Bảng trong màn hình dùng hàm `tbl()`: định dạng số theo ngôn ngữ trình duyệt, ô trống thay cho `None`, kèm nút xuất CSV.

## 5. Quá trình thực hiện (diễn biến thật)

| Việc | Kết quả |
|---|---|
| Extract batch 8 (31/01 → 07/02) | 16 giây |
| Transform batch 8 | 144.424 dòng đọc, 0 cách ly, 9,4 giây |
| Load batch 8 | SUCCESS, 15/15 đối soát đạt (RC-01: 782.153.509 = 782.153.509), 38,9 giây; mart refresh 3,6 giây |
| Sau batch 8 | Fact bán hàng 4.493 dòng (T01: 3.419, T02: 1.074); `fact_ad_spend` 4 dòng (T01: Web; T02: Web, App, Livestream) |
| Thanh toán đến muộn | 5 dòng `payment_method_key = 0` ngày 31/01 (batch 7) **đã được cập nhật sang khóa thật** ở batch 8, đúng thiết kế late-arriving; còn 3 dòng của ngày 07/02 chờ batch sau |
| Viết `questions.py`, chạy `test_app.py` | 10/10 màn hình, các số kiểm tra khớp SQL độc lập |
| Đọc lại khung Trả lời, chụp màn hình bằng Chrome không giao diện | Phát hiện các lỗi ở mục 7 và sửa |

Số liệu chính trên màn hình (batch 8):

| Câu | Số liệu |
|---|---|
| 1 | Bình quân ngày T02 (đến 07/02) 109,7 tr, tăng 22,8% so với T01 (89,3 tr/ngày); Điện Thoại - Máy Tính Bảng chiếm 50% doanh thu |
| 2 | 47 sản phẩm (2,0% số sản phẩm có bán) tạo 50% doanh thu; đơn có voucher 1.265.668 đ, cao hơn đơn không voucher 55,3% (814.789 đ); 7,3% số đơn dùng voucher |
| 3 | 14 ngày: 89 sản phẩm bán chạy – tồn thấp; 600 sản phẩm tồn nhiều – bán ít, trong đó 453 không bán được món nào |
| 4 | T01: chi phí bằng 0,11% doanh thu; T02 (đến 07/02): 1,08%; App ở T01 có doanh thu nhưng chưa có quảng cáo; Livestream ở T02 có quảng cáo nhưng chưa có doanh thu |
| 5 | Theo hạng lúc bán: Mall 104,7 tr, Preferred 340,4 tr, Normal 2,91 tỷ; 30,1 tr sẽ bị tính sai hạng nếu dùng hạng hiện tại; người bán 9455: Normal 13 dòng 3,1 tr, Mall (từ 25/01) 6 dòng 1,4 tr; giá bán thấp hơn giá niêm yết lúc bán 6,4% |

## 6. Kiểm tra kết quả

- `test_app.py`: **10/10 màn hình không lỗi**, 0 lỗi kiểm tra. Màn hình mới thêm các kiểm tra so với SQL độc lập: có đúng 5 tab; "Bình quân mỗi ngày" (109,7 tr); "Giá trị đơn có voucher" (1.265.668 đ); doanh thu theo 3 hạng lúc bán (Mall 104,7 tr, Preferred 340,4 tr, Normal 2,91 tỷ) — đều PASS.
- Ảnh chụp 5 tab ở lần chụp đầu (trước khi sửa lỗi mục 7) đã được xem; không có exception trên trang.
- **Chưa làm:** chưa chụp lại màn hình sau lần sửa cuối (bố cục câu 1, bảng câu 3, câu 4) vì WSL hết bộ nhớ (mục 7). Lần sửa cuối chỉ được kiểm bằng `test_app.py`. Chưa chạy lại bộ T1–T7 đầy đủ trên batch 8.

## 7. Vấn đề & cách xử lý

| Vấn đề | Nguyên nhân | Xử lý |
|---|---|---|
| Câu 3: "bán chạy" ngưỡng chỉ ≥ 2 món | Lượng bán rất thấp so với số sản phẩm (1.339/3.532 sản phẩm có bán trong 14 ngày) | Đổi từ top 20% sang top 10% (≥ 3 món) |
| Câu 3: nhóm "tồn nhiều, bán ít" luôn rỗng | Trung vị lượng bán = 1 món, điều kiện "< trung vị" không có sản phẩm nào | Đổi thành "có bán và ≤ trung vị" |
| Câu 2 viết "doanh thu khá phân tán" | Câu cố định, trong khi 2% sản phẩm tạo 50% doanh thu | Từ ngữ chọn theo số liệu (rất tập trung / khá tập trung / khá phân tán) |
| Số thập phân hiện dấu chấm (55.3%) | Dùng định dạng mặc định của Python | Hàm `pct()`, `dec()` đổi sang dấu phẩy |
| Phiên bản đầu của người bán in "từ 01/01" | `valid_from = 1900-01-01` | Hiện "từ đầu"; bảng để trống ngày đầu / ngày cuối |
| Câu 4: bảng đối chiếu hiện hai lần; App T01 hiện "Chi phí/DT 0,00%" | Gọi cả `st.dataframe` và `table()`; chi phí 0 vẫn tính tỷ lệ | Một bảng duy nhất qua `tbl()`; tỷ lệ để trống khi chưa có quảng cáo |
| Câu 3: hai bảng cạnh nhau bị cắt cột "Số ngày đủ hàng" | Cột danh mục chiếm chỗ | Bỏ cột danh mục ở hai bảng này (vẫn có ở bảng xuất CSV) |
| Câu 1: nút chọn chiều nằm dưới biểu đồ nó điều khiển | Thứ tự gọi trong code | Đưa nút lên trước hai biểu đồ |
| Chrome không giao diện mở `localhost:8501` bị treo | Windows thử IPv6 trước | Dùng `127.0.0.1:8501` |
| **WSL hết bộ nhớ** sau lần khởi động lại dashboard cuối: còn 24 MB trống trên 7.637 MB; dashboard chết, Docker trả 500, `wsl` báo `Wsl/Service/0x8007274c` | Khi WSL phản hồi lại, `ps` cho thấy **worker Mock chiếm 6,7 GB RSS** (serve 30 MB). Nhiều khả năng bộ nhớ đệm bảng `SharedTableCache` (tối ưu ngày 07/11) phình theo số ngày mô phỏng | **Chưa xử lý.** Cần người dùng cho phép khởi động lại worker (`pkill -f '[s]cripts.mock_platform worker'` rồi `start_all.sh` của worktree), sau đó bật lại dashboard. Về lâu dài: giới hạn kích thước bộ nhớ đệm hoặc tự khởi động lại worker sau mỗi N ngày |

## 8. Ảnh hưởng & bước tiếp theo

- Thay đổi: `dashboard/questions.py` (mới), `dashboard/app.py` (thêm màn hình, docstring), `dashboard/test_app.py` (thêm màn hình và kiểm tra).
- Kho: thêm batch 8 SUCCESS; watermark mới 07/02/2026.
- **Tiếp theo:** khôi phục WSL; chụp lại 5 tab để xác nhận lần sửa cuối; theo dõi bộ nhớ của worker Mock; chạy lại `bash dw/tests/run_tests.sh` trên batch 8; cập nhật Master Blueprint mục 7.2 và kịch bản demo với màn hình mới.
