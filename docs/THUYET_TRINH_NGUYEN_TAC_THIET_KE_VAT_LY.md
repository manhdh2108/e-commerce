# Các nguyên tắc thiết kế vật lý của kho dữ liệu — tài liệu thuyết trình

| | |
|---|---|
| Nguồn | Mục 5.4 của [ETL_VA_XAY_DUNG_KHO_DU_LIEU.md](ETL_VA_XAY_DUNG_KHO_DU_LIEU.md), đối chiếu với DDL ở [302_dimensions.sql](../dw/sql/30_dw/302_dimensions.sql) và [303_facts.sql](../dw/sql/30_dw/303_facts.sql) |
| Số liệu đo | [MASTER_BLUEPRINT.md](MASTER_BLUEPRINT.md) §5.4 và §8 (kho ở batch 7, dữ liệu đến 31/01/2026) |
| Cách dùng | Mỗi nguyên tắc có 5 phần: **là gì**, **vì sao**, **thể hiện trong DDL**, **câu để nói**, **câu hỏi có thể gặp**. Câu in nghiêng là lời nói |

## Câu mở đầu cho cả phần

*"Thiết kế vật lý trả lời câu hỏi: mô hình logic đã chốt rồi, thì cài trong database như thế nào để số liệu vừa đúng vừa nhanh. Em có 10 nguyên tắc. Điểm chung là em ưu tiên để chính database bảo vệ tính đúng đắn, chứ không chỉ dựa vào code ETL tự kiểm."*

## Bảng tổng quan

| # | Nguyên tắc | Mục đích chính |
|---|---|---|
| 1 | Khóa thay thế | Fact trỏ đúng phiên bản của dimension |
| 2 | Thành viên đặc biệt `-1` / `0` | Fact không có khóa rỗng; phân biệt "không có" và "chưa biết" |
| 3 | Khoảng hiệu lực nửa mở | Tra phiên bản bằng một điều kiện, không chồng không hở |
| 4 | Một phiên bản hiện hành mỗi khóa, do database bảo đảm | Chặn lỗi SCD ngay ở mức database |
| 5 | Tiền kiểu `numeric(18,2)` | Không sai số khi cộng tiền |
| 6 | `CHECK` nhúng công thức | Công thức nghiệp vụ không thể bị vi phạm |
| 7 | Partition theo tháng | Truy vấn theo tháng chỉ quét một phần dữ liệu |
| 8 | Khóa chính của fact = khóa nghiệp vụ + khóa partition | Upsert idempotent, tương thích partition |
| 9 | Index trên khóa ngoại | Join và drill nhanh |
| 10 | Từ điển dữ liệu từ một nguồn | Mô tả, nguồn gốc từng cột luôn khớp với thực tế |

---

## 1. Khóa thay thế (surrogate key)

**Là gì.** Mỗi dòng dimension có một khóa số riêng do kho tự cấp, tách khỏi khóa nghiệp vụ của hệ thống nguồn.

**Vì sao.** Với SCD2, một người bán có nhiều phiên bản. `seller_id` giống nhau ở mọi phiên bản nên không đủ để biết fact trỏ phiên bản nào. Khóa thay thế cho mỗi phiên bản một định danh riêng, nhờ đó đơn cũ trỏ phiên bản cũ, đơn mới trỏ phiên bản mới.

**Trong DDL.**

| Dimension | Khóa thay thế | Khóa nghiệp vụ |
|---|---|---|
| `dim_product`, `dim_seller`, `dim_customer` | `serial` (tự tăng): `product_key`, `seller_key`, `customer_key` | `product_id`, `seller_id`, `customer_id` |
| `dim_category` | `category_key` = mã danh mục Tiki | `category_id` |
| `dim_channel`, `dim_payment_method`, `dim_warehouse`, `dim_campaign`, `dim_promotion` | Dùng luôn ID nguồn làm khóa (các dimension này chỉ có một phiên bản) | `*_id` |

Quyết định D6: khóa danh mục lấy mã Tiki vì cây cố định và dễ đối chiếu với dữ liệu crawler.

**Câu để nói.** *"Em dùng khóa thay thế vì một người bán có thể có nhiều phiên bản theo thời gian. Mỗi phiên bản có khóa riêng, nên fact chỉ cần lưu khóa là biết đúng phiên bản tại lúc giao dịch."*

**Hỏi đáp.**
- *Sao không dùng thẳng `seller_id`?* Vì `seller_id` không phân biệt được các phiên bản. Mã nghiệp vụ vẫn được giữ trong dimension để nối với nguồn và để gom các phiên bản của cùng một người bán khi cần (ví dụ so "hạng lúc bán" với "hạng hiện tại").

---

## 2. Thành viên đặc biệt `-1` và `0`

**Là gì.** Mọi dimension có sẵn hai dòng cố định:

| Khóa | Ý nghĩa | Ví dụ |
|---|---|---|
| `-1` | **Không áp dụng** | Khách vãng lai, đơn không có chiến dịch, dòng hàng không dùng voucher |
| `0` | **Chưa xác định** | Có khách nhưng không tra được phiên bản; thanh toán đến muộn chưa biết phương thức |

**Vì sao.**
- Cột khóa ngoại trong fact đều `NOT NULL`, nên cần một giá trị thay cho "không có". Nếu để NULL, phép `JOIN` thông thường sẽ làm mất dòng và tổng doanh thu bị hụt.
- Tách hai trường hợp vì ý nghĩa nghiệp vụ khác nhau: `-1` là *bình thường* (53% đơn là khách vãng lai), còn `0` là *dữ liệu chưa đầy đủ* cần theo dõi. Khóa `0` được đếm và hiển thị trên dashboard, không bị giấu đi.

**Trong DDL.** Cuối `302_dimensions.sql` chèn sẵn cả hai dòng cho mọi dimension, dùng `ON CONFLICT DO NOTHING` nên chạy lại an toàn. `dim_date` không có thành viên đặc biệt vì ngày của fact luôn xác định.

**Câu để nói.** *"Fact của em không bao giờ có khóa rỗng. Khóa âm một là 'không áp dụng', ví dụ khách vãng lai. Khóa không là 'chưa xác định', và em đếm riêng để biết dữ liệu còn thiếu bao nhiêu."*

**Hỏi đáp.**
- *Khóa `0` có phải lỗi không?* Không hẳn. Ví dụ đơn hoàn tất cuối ngày nhưng giao dịch thanh toán ghi sang ngày sau sẽ tạm nhận `0`, rồi được cập nhật ở batch sau. Vì vậy đối soát RC-06i chỉ ghi thông tin, không chặn batch.

---

## 3. Khoảng hiệu lực nửa mở `[valid_from, valid_to)`

**Là gì.** Mỗi phiên bản SCD2 có `valid_from` (gồm) và `valid_to` (không gồm). Phiên bản hiện hành có `valid_to = 9999-12-31`.

**Vì sao.**
- **Một điều kiện tra khóa:** `ngày >= valid_from AND ngày < valid_to`. Không phải viết thêm `OR valid_to IS NULL`.
- **Không chồng, không hở:** ngày đổi thuộc về phiên bản mới. Phiên bản cũ kết thúc đúng ngày phiên bản mới bắt đầu, nên mỗi ngày thuộc đúng một phiên bản.
- **Phiên bản đầu bắt đầu từ `1900-01-01`:** mọi giao dịch đều tra được khóa, kể cả giao dịch cũ hơn ngày kho bắt đầu theo dõi.

**Ví dụ.** Người bán 9455 đổi `Normal` → `Mall` ngày 25/01:

| Phiên bản | `valid_from` | `valid_to` | Hạng |
|---|---|---|---|
| 1 | 1900-01-01 | 2026-01-25 | Normal |
| 2 | 2026-01-25 | 9999-12-31 | Mall |

Đơn hoàn tất 24/01 rơi vào phiên bản 1, đơn 25/01 rơi vào phiên bản 2.

**Trong DDL.** `valid_to date NOT NULL DEFAULT '9999-12-31'`, `CHECK (valid_from < valid_to)`; và câu tra khóa trong [load.py](../dw/etl/load.py):

```sql
LEFT JOIN dw.dim_seller ds ON ds.seller_id = s.seller_id
      AND s.completed_at::date >= ds.valid_from AND s.completed_at::date < ds.valid_to
```

**Câu để nói.** *"Mỗi phiên bản có khoảng hiệu lực nửa mở. Ngày đổi thuộc về phiên bản mới, nên hai phiên bản liền nhau không chồng và không hở, và em tra đúng phiên bản chỉ bằng một điều kiện."*

**Hỏi đáp.**
- *Sao mức chi tiết là ngày, không phải giờ?* Fact ghi nhận theo ngày hoàn tất. Nếu đổi hai lần trong cùng một ngày thì ETL sửa tại chỗ phiên bản đó, vì một ngày chỉ cần một phiên bản.

---

## 4. Một phiên bản hiện hành mỗi khóa, do database bảo đảm

**Là gì.** Ngoài việc ETL tự kiểm, chính database từ chối dữ liệu sai về SCD.

**Trong DDL** (ví dụ `dim_seller`):

```sql
UNIQUE (seller_id, valid_from)                                         -- không hai phiên bản cùng ngày hiệu lực
CHECK  (valid_from < valid_to)                                         -- khoảng hiệu lực hợp lệ
CREATE UNIQUE INDEX ux_dim_seller_current ON dim_seller (seller_id)
       WHERE is_current;                                               -- chỉ một phiên bản hiện hành
```

Cái cuối là **unique index một phần (partial)**: chỉ áp dụng cho các dòng có `is_current = true`. Nhờ đó một người bán có thể có nhiều phiên bản cũ nhưng không thể có hai phiên bản hiện hành.

**Vì sao.** Lỗi trong logic ETL không thể âm thầm làm sai dữ liệu. Nếu code vô tình mở phiên bản mới mà quên đóng phiên bản cũ, database báo lỗi ngay và transaction rollback.

**Lớp bảo vệ thứ hai.** Sau khi nạp, đối soát SCD-01 (không chồng lấn) và SCD-02 (đúng một phiên bản hiện hành mỗi khóa) kiểm lại, và `load_scd` còn kiểm số phiên bản đóng phải bằng số phiên bản mở.

**Câu để nói.** *"Em không chỉ tin vào code ETL. Bằng unique index một phần, database tự từ chối nếu một người bán có hai phiên bản hiện hành, và em kiểm thêm một lần nữa ở bước đối soát."*

---

## 5. Tiền kiểu `numeric(18,2)`

**Là gì.** Mọi cột tiền dùng `numeric(18,2)`: tối đa 18 chữ số, 2 chữ số thập phân.

**Vì sao.**
- Kiểu `numeric` là số thập phân chính xác; kiểu số thực (`float`) có sai số nhị phân, cộng nhiều dòng sẽ lệch.
- Nguồn dùng `numeric(24,6)` vì có phần lẻ do phân bổ giảm giá (quy tắc IR-06). Kho thu về 2 chữ số, và em đã **đo trước khi quyết định**: kiểm tra `quantity × unit_price − round(discount) = round(net)` cho kết quả **0 dòng lệch**, tức không mất độ chính xác.
- Đối soát tổng tiền (RC-01) so sánh tuyệt đối, nên không thể chấp nhận sai số tích lũy.

**Câu để nói.** *"Tiền em lưu bằng số thập phân chính xác, không dùng số thực, để cộng hàng triệu dòng vẫn không lệch. Em cũng đã kiểm trên dữ liệu thật rằng làm tròn về hai chữ số không làm mất độ chính xác."*

**Hỏi đáp.**
- *Sao không lưu số nguyên VND?* Hoa hồng và phân bổ giảm giá có thể sinh phần lẻ, giữ 2 chữ số để khớp với nguồn và đối soát chính xác.

---

## 6. `CHECK` nhúng công thức nghiệp vụ vào database

**Là gì.** Các quy tắc tính toán và miền giá trị được khai báo ngay trong bảng.

**Trong DDL** ([303_facts.sql](../dw/sql/30_dw/303_facts.sql)):

| Bảng | Ràng buộc |
|---|---|
| `fact_order_item` | `gross_amount = quantity × unit_price`; `net_revenue = gross_amount − discount_amount`; `quantity > 0`; `unit_price ≥ 0`; `discount_amount ≥ 0`; `net_revenue ≥ 0`; `0 ≤ commission_rate ≤ 1` |
| `fact_inventory_snapshot` | `quantity_available = quantity_on_hand − quantity_reserved`; `quantity_reserved ≤ quantity_on_hand`; các số lượng `≥ 0`; `stockout_flag ∈ {0,1}` |
| `fact_ad_spend` | `impressions ≥ clicks`; `cost_amount ≥ 0`; `active_days` từ 1 đến 31 |

**Vì sao.** Đây là lớp phòng thủ cuối cùng. Dù có lỗi trong ETL hay ai đó nạp tay, dữ liệu vi phạm công thức vẫn không vào được kho. Công thức nằm cạnh dữ liệu nên cũng đóng vai trò tài liệu.

**Quan hệ với DQ ở Transform.** DQ-03, DQ-17, DQ-19 kiểm cùng các điều kiện này ở bước Transform để **cách ly có lý do** từng dòng. `CHECK` ở kho là chốt chặn cuối: nếu lọt qua được Transform thì kho vẫn từ chối.

**Câu để nói.** *"Công thức như doanh thu thuần bằng thành tiền trừ giảm giá được em khai báo ngay trong bảng. Dữ liệu sai công thức sẽ bị database từ chối, dù đã lọt qua các bước trước."*

---

## 7. Partition theo tháng

**Là gì.** Hai fact lớn được chia thành các bảng con theo khoảng giá trị của `date_key`:

```sql
CREATE TABLE dw.fact_order_item ( ... ) PARTITION BY RANGE (date_key);
-- 36 partition theo tháng, 2025-01 → 2027-12, tên dạng fact_order_item_202601
-- + một partition default cho dữ liệu ngoài khoảng
```

Áp dụng cho `fact_order_item` và `fact_inventory_snapshot`. `fact_ad_spend` nhỏ nên không chia.

**Vì sao.** Tồn kho là bảng lớn nhất: khoảng 6,7 triệu dòng mỗi năm. Truy vấn theo tháng chỉ cần quét partition của tháng đó (partition pruning). `date_key` dạng `yyyymmdd` nên điều kiện theo tháng ánh xạ thẳng vào khoảng partition.

**Kết quả đo (thí nghiệm BM02, dữ liệu nhân bản có seed, chạy hai biến thể cho kết quả trùng hash):**

| Truy vấn | Tác động của partition |
|---|---|
| Doanh thu 1 tháng, **không có index** | Nhanh hơn ×2,96 (chỉ quét 1 partition, ~1/12 số buffer) |
| Tồn kho 1 tháng | Nhanh hơn ×1,35 |
| Truy vấn đã có index chọn lọc | ×0,95, **không có lợi** |
| Quét cả năm | ×0,84, **chậm hơn** do phải ghép nhiều partition |

**Kết luận trung thực:** partition có lợi khi điều kiện lọc theo khóa partition và không có index tốt; không có lợi khi quét toàn bộ. Em ghi cả các ca không lợi trong báo cáo.

**Câu để nói.** *"Em chia fact lớn theo tháng để truy vấn một tháng chỉ quét đúng phần dữ liệu của tháng đó. Em đã đo thật: nhanh gấp gần ba lần khi lọc một tháng, nhưng chậm hơn khi quét cả năm, nên em chỉ áp dụng cho hai fact lớn."*

**Hỏi đáp.**
- *Sao có partition `default`?* Để dữ liệu có `date_key` ngoài khoảng đã tạo (trước 2025 hoặc sau 2027) không làm lỗi lúc nạp.
- *Kết quả đo có đáng tin không?* Đo 15 lượt sau 3 lượt làm nóng, xáo thứ tự, kiểm kết quả trùng hash giữa các biến thể. Hạn chế: chạy một máy, trạng thái cache nóng, chưa đo chi phí ghi.

---

## 8. Khóa chính của fact = khóa nghiệp vụ + khóa partition

**Là gì.** Khóa chính `fact_order_item` là `(date_key, source_system, order_id, line_number)`.

**Vì sao có từng phần.**

| Cột | Vai trò |
|---|---|
| `order_id`, `line_number` | Định danh một dòng hàng của một đơn (grain của fact) |
| `source_system` | Dự phòng nhiều nguồn dùng trùng `order_id` |
| `date_key` | **Bắt buộc** vì PostgreSQL yêu cầu cột phân vùng nằm trong khóa chính của bảng partition |

**Vì sao `date_key` vào khóa vẫn đúng nghiệp vụ.** `date_key` là ngày hoàn tất, và `completed_at` của đơn không đổi sau khi hoàn tất, nên khóa vẫn duy nhất theo nghiệp vụ.

**Hệ quả quan trọng.** ETL upsert bằng chính khóa này:

```sql
INSERT INTO dw.fact_order_item (...) SELECT ... FROM tmp_fact_order_item
ON CONFLICT (date_key, source_system, order_id, line_number) DO UPDATE SET ...
```

Chạy lại batch không nhân đôi dòng (idempotent), và dòng đổi trạng thái sau (trả hàng) được cập nhật ở batch sau. Đã kiểm thử: chạy lại hai lần, 3.419 dòng và tổng doanh thu không đổi, hash dữ liệu trùng.

**Câu để nói.** *"Khóa chính của fact chính là khóa nghiệp vụ của dòng hàng, cộng ngày phân vùng. Nhờ vậy em nạp bằng upsert: chạy lại không nhân đôi dữ liệu, và dòng trả hàng sau này cập nhật đúng dòng cũ."*

---

## 9. Index trên khóa ngoại

**Là gì.** Ngoài index tự có của khóa chính, em tạo index cho các khóa ngoại hay dùng khi join và drill:

```sql
ix_foi_product  ON fact_order_item (product_key)
ix_foi_seller   ON fact_order_item (seller_key)
ix_foi_customer ON fact_order_item (customer_key)
ix_foi_order    ON fact_order_item (order_id)
ix_fis_product  ON fact_inventory_snapshot (product_key)
```

Các dimension SCD2 có thêm `(business_key, valid_from, valid_to)` cho việc tra phiên bản khi nạp fact, và bảng bridge danh mục có `ix_bch_desc (descendant_key)` cho chiều từ lá đi lên.

**Vì sao chỉ một số.** Mỗi index tốn dung lượng và làm chậm việc ghi. Em chọn cột hay lọc/join, và đo bằng thí nghiệm BM03 thay vì tạo hàng loạt.

**Kết quả BM03** (thử trong schema `bench`, ~2 triệu dòng bán hàng):

| Truy vấn | Kết quả |
|---|---|
| Lọc 1 người bán + 1 tháng | Không index: 286 ms. Index `(seller_key, date_key)`: 1,5 ms (**×189**) |
| Thứ tự cột trong index ghép | Cột so sánh bằng (`seller_key`) đứng trước cột khoảng (`date_key`) cho phạm vi quét hẹp nhất |
| Lọc theo ngày toàn sàn | Chỉ index `(date_key, seller_key)` giúp (×6,4); hai index kia ×0,94–0,96 |
| Chi phí | 13,5–16,9 MB mỗi index (3–4% kích thước bảng), dựng mất 6–17 giây |

Lưu ý: index ghép này **đã thử ở schema `bench`**, chưa được áp lên bảng `dw` thật. Đây là khuyến nghị dựa trên số đo, nên áp dụng nếu thực tế hay lọc người bán kèm ngày.

**Câu để nói.** *"Em không tạo index tràn lan. Em đo thật: lọc một người bán trong một tháng nhanh hơn khoảng 189 lần khi có index ghép đúng thứ tự cột, và cái giá chỉ vài phần trăm dung lượng bảng."*

---

## 10. Từ điển dữ liệu sinh từ một nguồn duy nhất

**Là gì.** Mô tả và nguồn gốc của từng cột được lưu trong chính database, rồi ghép thành từ điển:

| Thành phần | Nội dung |
|---|---|
| `COMMENT ON` | Mô tả ý nghĩa từng bảng, từng cột |
| `audit.column_lineage` | Cột này lấy từ bảng/cột nguồn nào, quy tắc biến đổi gì, loại cộng (A / SA / NA) |
| View `audit.data_dictionary` | Ghép hai nguồn trên với kiểu dữ liệu và ràng buộc NULL từ catalog của database |

Từ điển được xuất ra [M3_TU_DIEN_DU_LIEU.md](M3_TU_DIEN_DU_LIEU.md) bằng [export_dictionary.py](../dw/tools/export_dictionary.py).

**Vì sao.** Tài liệu viết tay dễ lệch với thực tế. Khi từ điển được sinh từ catalog của database, kiểu dữ liệu và ràng buộc luôn đúng; phần mô tả nằm cùng nơi với bảng nên khó bị bỏ quên. Kiểm thử T1 xác nhận từ điển phủ **200/200 cột** của schema `dw`.

**Câu để nói.** *"Từ điển dữ liệu của em không viết tay rời rạc mà sinh từ chính database. Mô tả và nguồn gốc cột nằm trong database, nên từ điển luôn khớp với bảng thật, và kiểm thử xác nhận phủ đủ 200 trên 200 cột."*

---

## Lời kết cho cả phần

*"Tóm lại, thiết kế vật lý của em theo ba mục tiêu. Đúng: khóa thay thế, khoảng hiệu lực và ràng buộc để database tự bảo vệ số liệu. Truy vết được: thành viên đặc biệt và từ điển dữ liệu để biết rõ dữ liệu nào chưa đầy đủ và từng cột đến từ đâu. Nhanh: partition và index, được chọn dựa trên số đo chứ không phải phỏng đoán."*

## Những điểm nên nói thẳng nếu bị hỏi

- Partition và index ghép **không phải lúc nào cũng có lợi**; các ca không lợi (quét cả năm, truy vấn đã có index chọn lọc) được ghi trong báo cáo.
- Số đo hiệu năng dùng **dữ liệu nhân bản** có seed, vì fact thật còn nhỏ (3.419 dòng bán hàng ở batch 7); trên dữ liệu thật, lợi ích của materialized view chỉ khoảng ×4.
- Index ghép `(seller_key, date_key)` mới được **thử ở schema `bench`**, chưa áp lên bảng `dw`.
- Giá vốn là **ước tính**, nên các cột `*_est` mang hậu tố đó.
