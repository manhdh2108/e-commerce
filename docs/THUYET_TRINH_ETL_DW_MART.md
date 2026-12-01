# Tài liệu thuyết trình: ETL → Xây dựng kho dữ liệu → Mart

| | |
|---|---|
| Dùng cho | Thuyết trình bảo vệ môn Kho dữ liệu (PTIT) |
| Thứ tự trình bày | Phần A: ETL · Phần B: Xây dựng DW (grain → fact → dimension → kỹ thuật) · Phần C: Mart |
| Cách đọc | Mỗi mục có **ý chính** (để làm slide), **câu để nói** (in nghiêng) và **câu hỏi có thể gặp** |
| Số liệu | Đo trên kho ở batch 7, dữ liệu mô phỏng đến 31/01/2026 ([MASTER_BLUEPRINT.md](MASTER_BLUEPRINT.md)) |
| Tài liệu chi tiết | [ETL_VA_XAY_DUNG_KHO_DU_LIEU.md](ETL_VA_XAY_DUNG_KHO_DU_LIEU.md) · [THUYET_TRINH_NGUYEN_TAC_THIET_KE_VAT_LY.md](THUYET_TRINH_NGUYEN_TAC_THIET_KE_VAT_LY.md) |

## Dàn ý và thời lượng gợi ý

| Phần | Nội dung | Thời lượng |
|---|---|---|
| 0 | Mở đầu: bài toán và kiến trúc | 1 phút |
| A | ETL: Extract → Transform → Load → Đối soát | 4 phút |
| B | Xây dựng DW: grain, fact, dimension, khóa thay thế, các kỹ thuật | 6 phút |
| C | Mart: tháp phân tầng, materialized view, drill-across | 2 phút |
| — | Kết luận, giới hạn | 1 phút |

---

## 0. Mở đầu

**Ý chính**
- Sàn thương mại điện tử nhiều người bán; OLTP chỉ lưu **trạng thái hiện tại**.
- Ví dụ: người bán đổi hạng `Normal` → `Mall` thì giá trị cũ bị ghi đè → không trả lời được "doanh thu theo hạng **tại lúc bán**".
- Ngoài ra: mã không thống nhất giữa các hệ thống, grain khác nhau, truy vấn phân tích tranh tài nguyên với giao dịch.

**Kiến trúc:** nguồn → `raw` → `stg` → `dw` → `mart` → dashboard, kèm lớp `audit` ghi mọi batch.

```mermaid
flowchart LR
  SRC["Nguồn<br/>OLTP 33 bảng + crawler Tiki"] -->|Extract| RAW["raw<br/>bất biến"]
  RAW -->|Transform| STG["stg<br/>đã làm sạch"]
  STG -->|Load| DW["dw<br/>3 fact · 14 dim · 2 bridge"]
  DW -->|Refresh| MART["mart<br/>8 materialized view"]
  MART --> DASH["Dashboard"]
```

*"Bài toán của nhóm em là một sàn thương mại điện tử nhiều người bán. Hệ thống giao dịch chỉ lưu trạng thái hiện tại, nên không trả lời được các câu hỏi theo thời gian, ví dụ doanh thu theo hạng người bán tại thời điểm bán. Vì vậy em xây kho dữ liệu theo luồng một chiều: nguồn, lớp thô, lớp chuẩn hóa, kho, rồi mart cho báo cáo."*

---

# PHẦN A — QUÁ TRÌNH ETL

## A.1. Tổng quan một batch

**Ý chính**
- Mỗi lần chạy là một **batch**, phủ một khoảng ngày đã hoàn tất.
- Trạng thái: `RUNNING → EXTRACTED → TRANSFORMED → SUCCESS` (hoặc `FAILED`).
- Load dimension, load fact và đối soát nằm trong **một transaction**: lệch là rollback.

```mermaid
flowchart LR
  E["Extract<br/>OLTP → raw"] --> T["Transform<br/>raw → stg + DQ"] --> L["Load<br/>dim → fact"] --> R{"Đối soát"}
  R -- đạt --> S["SUCCESS<br/>refresh mart"]
  R -- lệch --> F["Rollback<br/>FAILED"]
```

*"ETL của em chạy theo batch. Mỗi batch đi qua ba bước: trích xuất, biến đổi và nạp, rồi đối soát. Bước nạp và đối soát nằm chung một transaction, nên nếu số liệu lệch thì toàn bộ được hoàn tác, kho không bao giờ có dữ liệu dở dang."*

## A.2. Extract

**Ý chính**
- **Tăng dần theo watermark:** watermark là ngày mô phỏng cuối cùng đã hoàn tất. Mỗi batch lấy dữ liệu trong khoảng `watermark cũ < ngày ≤ watermark mới`.
- **Ba mức lấy dữ liệu:**

| Mức | Bảng | Cách lọc |
|---|---|---|
| Theo cột ngày | Đơn hàng, tồn kho, biến động kho, quảng cáo, trả hàng | Cột ngày của chính bảng; riêng đơn hàng lọc theo 4 mốc tạo / cập nhật / hoàn tất / hủy, thêm đơn có thanh toán hoặc trả hàng mới |
| Theo bảng cha | Dòng hàng, thanh toán, voucher của dòng | Theo `order_id` của các đơn đã chọn |
| Toàn bộ | Mọi dimension (sản phẩm, người bán, khách…) | Lấy hết để so sánh phát hiện thay đổi cho SCD |

- **Một snapshot nhất quán:** đọc mọi bảng trong một transaction `REPEATABLE READ READ ONLY`, bằng role chỉ có quyền đọc.
- **`raw` bất biến:** trigger chặn `UPDATE`/`DELETE`/`TRUNCATE`; mỗi dòng có `batch_id`, `extracted_at`, `row_hash`; mỗi bảng có checksum.

*"Extract của em chạy tăng dần theo watermark, tức ngày mô phỏng cuối cùng đã hoàn tất. Mỗi batch chỉ lấy những dòng phát sinh sau watermark cũ đến watermark mới. Bảng giao dịch lọc theo cột ngày, bảng con đi theo đơn cha, còn dimension lấy toàn bộ để phục vụ SCD. Dữ liệu thô được khóa không cho sửa, nên luôn có bản gốc để đối chiếu."*

**Hỏi đáp**
- *Sao không chỉ lọc theo ngày tạo?* Đơn đặt 10/01 nhưng hoàn tất 12/01; nếu chỉ lọc ngày tạo thì sẽ sót lần hoàn tất. Thanh toán COD thu muộn cũng không làm đổi ngày cập nhật của đơn, nên em lọc thêm theo thanh toán.
- *Batch lỗi thì sao?* Watermark chỉ lấy từ batch thành công, nên lần sau trích lại đúng khoảng đó.

## A.3. Transform

**Ý chính**
- **Chuẩn hóa:** ép kiểu, `trim`, che số điện thoại/email, đưa tỷ lệ về 0–1, tiền về `numeric(18,2)`.
- **Tích hợp mã giữa các hệ thống** bằng bảng ánh xạ: SKU → `product_id`; `WEB`/`Web`/`MOBILE_APP` → 3 kênh chuẩn; 57 cách viết tỉnh → 34 tỉnh.
- **Tính cột dẫn xuất:** giá vốn ước tính, hoa hồng, trọng số voucher, hash phục vụ SCD.
- **Kiểm tra chất lượng:** 22 quy tắc DQ ở Transform (+1 ở Load), hai mức:
  - **ERROR** → cách ly vào `audit.quarantine` kèm lý do và toàn bộ dòng gốc, **không** nạp.
  - **WARN** → vẫn nạp, gắn cờ cảnh báo.
- **Khử trùng** theo khóa nghiệp vụ; **kiểm đếm** đọc = ghi + cách ly + trùng; **ngưỡng 5%** cách ly thì dừng batch.

*"Ở bước Transform, em lấy dữ liệu thô, làm sạch và chuẩn hóa, thống nhất các mã không đồng nhất giữa các hệ thống như SKU, kênh bán hay tên tỉnh, rồi kiểm tra bằng các quy tắc chất lượng. Dòng sai nặng bị cách ly kèm lý do, dòng chỉ đáng chú ý thì vẫn giữ và được đánh dấu, nhờ đó chỉ dữ liệu đạt chuẩn mới đi tiếp vào kho."*

**Minh chứng:** chèn có chủ đích 7 loại lỗi vào một batch kiểm thử riêng → batch này cách ly 67 dòng so với 37 của batch nền. Nói rõ đây là lỗi **chèn**, không phải lỗi của nguồn.

## A.4. Load và đối soát

**Ý chính**
- **Dimension trước, fact sau** vì fact cần khóa của dimension.
- Dimension xử lý lịch sử bằng SCD; fact **tra khóa theo ngày giao dịch**.
- Fact **upsert theo khóa nghiệp vụ** → chạy lại không nhân đôi.
- **15 kiểm tra đối soát** mỗi batch: tổng tiền, số dòng, trọng số bridge, tồn kho, chi phí quảng cáo, khóa ngoại mồ côi, phiên bản SCD không chồng lấn.

*"Ở bước Load, em nạp dimension trước rồi đến fact. Fact tra khóa theo đúng ngày giao dịch, nên đơn cũ luôn trỏ phiên bản cũ của người bán hay sản phẩm. Em nạp bằng upsert nên chạy lại không bị nhân đôi. Cuối cùng em đối soát tổng tiền và số dòng giữa lớp chuẩn hóa và kho; lệch là rollback."*

**Hỏi đáp**
- *Chứng minh chạy lại an toàn thế nào?* Nạp lại batch mới nhất hai lần: 3.419 dòng, tổng doanh thu 2.590.938.257 đ, hash dữ liệu trùng trước và sau.

---

# PHẦN B — XÂY DỰNG KHO DỮ LIỆU

## B.1. Quy trình thiết kế (4 bước Kimball)

**Ý chính:** chọn quy trình nghiệp vụ → **chốt grain** → chọn dimension → chọn measure.

*"Em thiết kế theo bốn bước của Kimball. Quan trọng nhất là chốt grain trước, tức một dòng fact nghĩa là gì, rồi mới chọn dimension và measure. Grain sai thì mọi thứ phía sau đều sai."*

Ba quy trình nghiệp vụ: **Bán hàng**, **Tồn kho**, **Marketing** → ba fact.

## B.2. Grain — mức hạt

**Ý chính**
- **Grain** = câu trả lời cho "một dòng trong fact là gì".
- Chọn mức **atomic** (chi tiết nhất) để tổng hợp lên mức nào cũng được.

| Fact | Loại fact | Grain: một dòng là… | Khóa |
|---|---|---|---|
| `fact_order_item` | **Transaction** | Một dòng sản phẩm của một đơn đã hoàn tất, ghi nhận vào **ngày hoàn tất** | `(date_key, source_system, order_id, line_number)` |
| `fact_inventory_snapshot` | **Periodic snapshot** | Tồn của một sản phẩm tại một kho **cuối một ngày** | `(date_key, product_key, warehouse_key)` |
| `fact_ad_spend` | **Periodic** (tháng) | Chi phí của một chiến dịch trên một kênh trong **một tháng** | `(month_key, campaign_key, channel_key)` |

Các quyết định đáng nói:
- Doanh thu ghi vào **ngày hoàn tất**, không phải ngày đặt; ngày đặt vẫn giữ làm vai trò thứ hai.
- Không đẩy tổng của đơn xuống từng dòng vì chia lại gây sai số.
- Snapshot tồn kho **thưa**: *không có dòng* = không kinh doanh, khác *tồn = 0* (hết hàng).
- Quảng cáo có số liệu theo ngày nhưng fact ở mức tháng có chủ đích, vì so với doanh thu ở mức tháng–kênh; bản ngày giữ ở `stg`.

*"Em có ba fact với ba loại grain. Fact bán hàng là fact giao dịch, mỗi dòng là một dòng sản phẩm của đơn đã hoàn tất. Fact tồn kho là snapshot định kỳ, mỗi dòng là tồn của một sản phẩm ở một kho cuối ngày. Fact quảng cáo theo tháng, mỗi dòng là chi phí của một chiến dịch trên một kênh trong tháng."*

**Hỏi đáp**
- *Sao chọn ngày hoàn tất?* Doanh thu chỉ chắc chắn khi đơn hoàn tất; đơn đặt rồi hủy không tính.

## B.3. Xây dựng bảng fact

**Ý chính**
- Fact chứa **khóa ngoại tới dimension** + **measure** (số đo).
- Phân loại measure:

| Loại | Ví dụ | Quy tắc |
|---|---|---|
| **Additive** (A) | Doanh thu, số lượng, chi phí | Cộng được qua mọi chiều |
| **Semi-additive** (SA) | Tồn kho | **Không cộng qua thời gian**; dùng tồn cuối kỳ hoặc bình quân |
| **Non-additive** (NA) | Giá trị đơn bình quân (AOV), tỷ lệ trả hàng, CTR | Không bao giờ cộng; tính lại từ tử và mẫu |

- Ví dụ semi-additive thật: tồn cuối kỳ **5.669.223**, nếu cộng qua các ngày thì ra **175.754.845** — sai.
- Công thức được bảo vệ bằng `CHECK`: `gross = quantity × unit_price`, `net = gross − discount`, `0 ≤ commission_rate ≤ 1`, `available = on_hand − reserved`.
- Fact lớn **partition theo tháng** (36 partition + default).

*"Fact gồm khóa ngoại và số đo. Em phân loại số đo thành ba loại. Doanh thu cộng được. Tồn kho chỉ cộng được theo sản phẩm, kho, không cộng theo thời gian, vì cộng tồn của 30 ngày không ra tồn cuối tháng. Còn các tỷ lệ như giá trị đơn bình quân thì phải tính lại từ tổng, không bao giờ cộng hay lấy trung bình của trung bình."*

## B.4. Xây dựng bảng dimension

**Ý chính**
- Dimension chứa **thuộc tính mô tả** để lọc, nhóm, diễn giải fact.
- 14 dimension: ngày, tháng, sản phẩm, danh mục, người bán, hạng người bán (SCD3), khách, hồ sơ khách (mini), kênh, phương thức thanh toán, kho, chiến dịch, voucher, nhóm voucher.
- Chọn chiến lược lịch sử theo câu hỏi: thuộc tính **làm đổi cách đọc số liệu quá khứ** (hạng, tỉnh, giá, danh mục) → giữ lịch sử; thuộc tính **chỉ để nhận diện** (tên, liên hệ) → ghi đè.

| Dimension | Lịch sử |
|---|---|
| Ngày, Tháng | SCD0 (không đổi) |
| Sản phẩm, Người bán, Khách | SCD2 + SCD1 |
| Hạng người bán | SCD3 |
| Hồ sơ khách | Mini-dimension |
| Danh mục | SCD1 + bảng closure |
| Kênh, Kho, Thanh toán, Chiến dịch, Voucher | SCD1 |

## B.5. Khóa thay thế (surrogate key)

**Ý chính**
- Khóa **nhân tạo do kho tự cấp** (số tự tăng), **không mang nghĩa nghiệp vụ**. Khác với **khóa nghiệp vụ** của nguồn (`seller_id`).
- Lý do: với SCD2, một người bán có nhiều phiên bản, `seller_id` bị lặp → mỗi phiên bản cần một khóa riêng để fact trỏ đúng.

| `seller_key` (thay thế) | `seller_id` (nghiệp vụ) | Hạng | Hiệu lực |
|---|---|---|---|
| 101 | 9455 | Normal | 1900-01-01 → 2026-01-25 |
| 782 | 9455 | Mall | 2026-01-25 → 9999-12-31 |

- Chỉ ba dimension SCD2 (sản phẩm, người bán, khách) dùng `serial`. Dimension nhỏ chỉ có một dòng mỗi đối tượng nên dùng luôn ID nguồn làm khóa.
- Khóa nghiệp vụ **vẫn giữ** trong dimension để nối về nguồn và gom các phiên bản.

**Thành viên đặc biệt:** mọi dimension có sẵn `-1` = *Không áp dụng* (khách vãng lai, không voucher) và `0` = *Chưa xác định*. Fact không bao giờ có khóa rỗng.

*"Khóa thay thế là khóa nhân tạo do kho tự cấp. Em cần nó vì một người bán có nhiều phiên bản theo thời gian mà mã người bán của nguồn thì giống nhau ở mọi phiên bản. Ngoài ra em có hai khóa đặc biệt: âm một là không áp dụng, như khách vãng lai, và không là chưa xác định, được đếm riêng để theo dõi."*

## B.6. Các kỹ thuật dimension nâng cao

### B.6.1. SCD — Slowly Changing Dimension

| Loại | Cách làm | Áp dụng | Câu hỏi trả lời |
|---|---|---|---|
| **SCD0** | Không bao giờ đổi | Ngày, tháng | — |
| **SCD1** | Ghi đè, mất giá trị cũ | Tên shop, liên hệ; dimension nhỏ | Giá trị đúng nhất hiện tại |
| **SCD2** | Thêm phiên bản mới, đóng phiên bản cũ | Hạng / tỉnh / trạng thái người bán; tỉnh khách; giá / danh mục / trạng thái bán của sản phẩm | Thuộc tính **lúc giao dịch** là gì |
| **SCD3** | Thêm cột "giá trị trước" | `current_tier`, `previous_tier`, `tier_changed_on` | Vừa đổi từ đâu sang đâu |

**Cách làm SCD2 trong dự án — so snapshot + hash:**

```mermaid
flowchart TD
  S["Dòng mới từ stg"] --> N{"Đã có trong dim?"}
  N -- Chưa --> I["Thêm phiên bản đầu<br/>valid_from = 1900-01-01"]
  N -- Có --> H{"Hash thuộc tính SCD2<br/>có khác?"}
  H -- Không --> X["Không làm gì"]
  H -- Có --> D{"Ngày hiệu lực<br/>so với phiên bản hiện hành"}
  D -- "Sau" --> O["Đóng bản cũ: valid_to = ngày đổi<br/>Mở bản mới: valid_from = ngày đổi"]
  D -- "Cùng ngày" --> E["Sửa tại chỗ"]
  D -- "Trước (đến muộn)" --> Q["Cách ly DQ-23<br/>không sửa hồi tố"]
```

- OLTP không có lịch sử, nên kho **tự tạo lịch sử** bằng cách so snapshot mỗi batch với phiên bản hiện hành.
- Hai hash tách thay đổi SCD1 và SCD2 bằng một phép so sánh.
- Khoảng hiệu lực **nửa mở** `[valid_from, valid_to)`: ngày đổi thuộc phiên bản mới, không chồng không hở.
- Database tự bảo vệ: unique index `WHERE is_current` → không thể có hai phiên bản hiện hành.

**Ví dụ thật:** người bán **9455** đổi `Normal → Mall` ngày 25/01: 13 dòng bán trước đó trỏ hạng Normal, 3 dòng sau đó trỏ hạng Mall.

*"Em dùng SCD2 cho những thuộc tính ảnh hưởng đến cách đọc số liệu quá khứ. Vì nguồn không có lịch sử, mỗi batch em so snapshot với phiên bản hiện hành trong kho. Có thay đổi thì em đóng phiên bản cũ và mở phiên bản mới. Ví dụ người bán 9455 lên hạng Mall ngày 25/01, các đơn trước đó vẫn được tính vào hạng Normal."*

**Hỏi đáp**
- *Thay đổi đến muộn sao không sửa lại lịch sử?* Sửa hồi tố phải gán lại khóa cho fact đã nạp, làm đổi số liệu đã báo cáo. Em cách ly để giữ ổn định và có dấu vết.
- *Có SCD2 giá thật không?* Mock không có hành động đổi giá, nên SCD2 giá chỉ được kiểm chứng bằng ca kiểm thử có kiểm soát (10/10 đạt).

### B.6.2. Mini-dimension

**Ý chính**
- Hạng khách đổi ~25 lượt/ngày, mức chi tiêu và tần suất đổi sau mỗi đơn. Nếu làm SCD2 trên bảng khách, bảng sẽ phình rất nhanh.
- Giải pháp: tách phần **hay đổi** sang một bảng nhỏ **sinh sẵn mọi tổ hợp**: 5 hạng × 5 nhóm chi tiêu 12 tháng × 5 nhóm tần suất = **125 dòng**.
- Fact trỏ thẳng đến bảng này qua `customer_profile_key`.
- Hồ sơ tính từ lịch sử mua **trước** ngày giao dịch, nên đơn đầu tiên luôn là "Chưa mua / 0 đơn".

*"Thuộc tính của khách như hạng, mức chi tiêu thay đổi quá thường xuyên để dùng SCD2. Em tách chúng ra một mini-dimension 125 tổ hợp sinh sẵn, và fact trỏ thẳng tới nó. Nhờ vậy em biết khách ở nhóm nào lúc mua mà bảng khách không bị phình ra."*

### B.6.3. Bridge table — quan hệ nhiều–nhiều (voucher)

**Ý chính**
- Một dòng hàng có thể dùng nhiều voucher. Nối thẳng thì dòng hàng bị nhân bản → doanh thu tính trùng.
- Giải pháp: fact giữ đúng grain, chỉ thêm **một** `promotion_group_key`. Bảng bridge nối nhóm với từng voucher kèm **`weighting_factor`**, tổng trọng số mỗi nhóm = 1.

```mermaid
erDiagram
  fact_order_item }o--|| dim_promotion_group : promotion_group_key
  dim_promotion_group ||--o{ bridge_promotion_group : ""
  dim_promotion ||--o{ bridge_promotion_group : ""
```

- Ví dụ: dòng giảm 30.000 đ gồm voucher A 20.000 và B 10.000 → trọng số 0,667 / 0,333; fact vẫn 1 dòng.
- Truy vấn đúng: `sum(discount_amount × weighting_factor)`. Quên nhân trọng số thì ra 60.000 thay vì 30.000.

*"Quan hệ giữa dòng hàng và voucher là nhiều nhiều. Để không tính trùng, em dùng bảng bridge có trọng số, tổng trọng số mỗi nhóm bằng một. Fact vẫn giữ nguyên một dòng cho mỗi dòng hàng."*

**Nói thẳng:** mock chỉ áp 1 voucher mỗi đơn nên trên dữ liệu thật trọng số luôn bằng 1; ca nhiều voucher chưa kiểm chứng.

### B.6.4. Bridge phân cấp — closure table cho cây danh mục

**Ý chính**
- Cây danh mục **không cân bằng** (sâu 2–4 cấp, 77 nút) → không dùng được cột cố định `cấp_1, cấp_2…`.
- Bảng closure lưu **mọi cặp tổ tiên – hậu duệ** kèm độ sâu, kể cả cặp tự thân.
- Truy vấn cây con chỉ là một phép `JOIN`, không cần đệ quy.
- Kiểm chứng: tổng doanh thu qua 5 danh mục gốc = tổng trực tiếp trên fact → không cộng lặp.

*"Danh mục sản phẩm là cây không đều cấp. Em dùng bảng closure lưu sẵn mọi cặp cha con, nên muốn cộng doanh thu theo bất kỳ nút nào chỉ cần một phép join."*

### B.6.5. Conformed dimension — dimension dùng chung

**Ý chính**
- Một dimension **giống hệt nhau** (cùng khóa, cùng thuộc tính) được nhiều fact dùng chung.
- Nhờ đó các fact so sánh được với nhau (**drill-across**).
- Thể hiện bằng **bus matrix**:

| Dimension | Bán hàng | Tồn kho | Quảng cáo |
|---|:-:|:-:|:-:|
| Ngày / Tháng | ✔ | ✔ | ✔ (Tháng) |
| Sản phẩm | ✔ | ✔ | — |
| Danh mục | ✔ | ✔ | — |
| Kênh | ✔ | — | ✔ |
| Chiến dịch | ✔ | — | ✔ |
| Người bán, Khách, Hồ sơ khách, Thanh toán, Voucher | ✔ | — | — |
| Kho | — | ✔ | — |

- Ba fact dùng chung dimension → mô hình **galaxy schema** (fact constellation).

*"Ba fact của em dùng chung các dimension như ngày, sản phẩm, kênh. Đây là dimension dùng chung, nhờ đó em đặt doanh thu cạnh chi phí quảng cáo theo cùng tháng, cùng kênh mà không bị lệch định nghĩa."*

### B.6.6. Role-playing dimension

**Ý chính**
- **Một** bảng dimension đóng **nhiều vai trò** trong cùng một fact.
- `dim_date` xuất hiện hai lần trong `fact_order_item`: `date_key` = **ngày hoàn tất**, `order_date_key` = **ngày đặt**.
- Không cần tạo hai bảng ngày.

*"Bảng ngày của em đóng hai vai trong fact bán hàng: ngày hoàn tất và ngày đặt. Cùng một bảng nhưng nối qua hai khóa khác nhau, nên em phân tích được cả doanh thu theo ngày ghi nhận lẫn thời gian từ lúc đặt đến lúc hoàn tất."*

### B.6.7. Degenerate dimension

**Ý chính**
- Mã đơn `order_code` nằm **ngay trong fact**, không có bảng dimension riêng.
- Nó không có thuộc tính mô tả nào khác, nhưng cần để gom các dòng của cùng một đơn và tra cứu.

*"Mã đơn hàng em để thẳng trong fact, gọi là degenerate dimension, vì nó không có thuộc tính nào khác để tách thành bảng riêng."*

## B.7. Sơ đồ tổng thể

```mermaid
erDiagram
  dim_date ||--o{ fact_order_item : "hoàn tất / đặt"
  dim_product ||--o{ fact_order_item : ""
  dim_category ||--o{ fact_order_item : ""
  dim_seller ||--o{ fact_order_item : ""
  dim_customer ||--o{ fact_order_item : ""
  dim_customer_profile ||--o{ fact_order_item : ""
  dim_channel ||--o{ fact_order_item : ""
  dim_payment_method ||--o{ fact_order_item : ""
  dim_campaign ||--o{ fact_order_item : ""
  dim_promotion_group ||--o{ fact_order_item : ""
  dim_promotion_group ||--|{ bridge_promotion_group : ""
  dim_promotion ||--o{ bridge_promotion_group : ""
  dim_date ||--o{ fact_inventory_snapshot : ""
  dim_product ||--o{ fact_inventory_snapshot : ""
  dim_warehouse ||--o{ fact_inventory_snapshot : ""
  dim_category ||--o{ fact_inventory_snapshot : ""
  dim_month ||--o{ fact_ad_spend : ""
  dim_campaign ||--o{ fact_ad_spend : ""
  dim_channel ||--o{ fact_ad_spend : ""
  dim_category ||--o{ bridge_category_hierarchy : ""
```

**Bảng tóm tắt kỹ thuật (dùng làm slide tổng kết phần B):**

| Kỹ thuật | Ở đâu trong dự án |
|---|---|
| Grain atomic, 3 loại fact | `fact_order_item`, `fact_inventory_snapshot`, `fact_ad_spend` |
| Khóa thay thế, thành viên `-1` / `0` | `dim_product`, `dim_seller`, `dim_customer`; mọi dimension |
| SCD0 / 1 / 2 / 3 | Ngày · tên, liên hệ · hạng, tỉnh, giá · `dim_seller_tier_t3` |
| Mini-dimension | `dim_customer_profile` |
| Bridge nhiều–nhiều có trọng số | `bridge_promotion_group` |
| Bridge phân cấp (closure) | `bridge_category_hierarchy` |
| Conformed dimension, galaxy schema | Ngày, sản phẩm, danh mục, kênh, chiến dịch |
| Role-playing | `date_key` / `order_date_key` |
| Degenerate | `order_code` |
| Additive / Semi-additive / Non-additive | Doanh thu · tồn kho · AOV, tỷ lệ |

---

# PHẦN C — XÂY DỰNG MART

## C.1. Tháp phân tầng

**Ý chính:** mart là lớp tổng hợp sẵn cho báo cáo, xây từ fact atomic.

```mermaid
flowchart BT
  L1["Tầng 1 · Atomic (dw)<br/>3 fact + dimension"] --> L2["Tầng 2 · Ngày<br/>ngày × sản phẩm"]
  L2 --> L3["Tầng 3 · Tháng<br/>× danh mục / kênh / hạng người bán / tỉnh khách / voucher<br/>tồn kho tháng · quảng cáo tháng"]
  L3 --> L4["Tầng 4 · KPI năm / quý / tháng<br/>tính từ fact atomic"]
```

## C.2. Materialized view

**Ý chính**
- **8 materialized view**, mỗi cái có unique index để **refresh song song** (`CONCURRENTLY`): dashboard vẫn đọc được lúc đang làm mới.
- MV chỉ lưu **số cộng được** và số đếm đúng tại grain của nó; tỷ lệ tính lại trong view từ tử và mẫu.
- Số đếm đơn, khách đặt hậu tố `_na` vì **không cộng** lên mức cao hơn (một đơn có nhiều dòng). KPI theo năm/quý/tháng tính trực tiếp từ fact bằng `GROUPING SETS`.
- Refresh **chỉ sau khi batch thành công**. Refresh lỗi thì batch vẫn thành công, mart giữ bản cũ và dashboard báo "dữ liệu cũ".
- MV thể hiện SCD: `mv_sales_month_seller_tier` có cả **hạng lúc bán** và **hạng hiện tại**.

**Hiệu quả đo được:** doanh thu tháng × danh mục trên ~2 triệu dòng: 6.170 ms → **2,5 ms**. Trên dữ liệu thật còn nhỏ, lợi ích chỉ khoảng ×4.

*"Mart của em gồm tám materialized view theo tháp phân tầng, từ ngày lên tháng. Em chỉ lưu sẵn những số cộng được, còn tỷ lệ thì tính lại từ tổng để không sai. Mart chỉ làm mới sau khi batch thành công, và làm mới song song nên dashboard không bị gián đoạn."*

## C.3. Drill-across

**Ý chính**
- So sánh **hai fact** qua dimension dùng chung: tổng hợp từng fact riêng, rồi ghép theo dimension chung.
- Dùng **`FULL OUTER JOIN`** để giữ nhóm chỉ có một phía. Thực tế: kênh App có doanh thu nhưng chưa có chi phí quảng cáo; `INNER JOIN` sẽ làm mất doanh thu đó.
- Ghép bán hàng với tồn kho theo **mã sản phẩm**, không theo khóa thay thế, vì một sản phẩm có nhiều phiên bản SCD2.

*"Để so doanh thu với chi phí quảng cáo, em tổng hợp từng fact riêng rồi ghép theo tháng và kênh bằng full outer join, để không mất nhóm chỉ có một phía, ví dụ kênh có doanh thu nhưng chưa chạy quảng cáo."*

## C.4. Dashboard và kiểm tra nhất quán

- 24 KPI định nghĩa ở một nơi (`mart.kpi_definitions`).
- View `mart.v_consistency_check`: 21 kiểm tra nhất quán chạy ~1,3 giây, dùng khi demo.
- Dashboard Streamlit, role chỉ đọc.

---

## Kết luận

*"Tóm lại, ETL của em nạp tăng dần, có kiểm tra chất lượng và đối soát, chạy lại không sai. Kho được thiết kế từ grain, dùng khóa thay thế, SCD, mini-dimension, bridge và dimension dùng chung để trả lời đúng các câu hỏi theo thời gian. Mart tổng hợp sẵn để báo cáo nhanh. Bộ kiểm thử 58 trên 58 ca đạt."*

## Giới hạn nên nói thẳng nếu bị hỏi

| Điểm | Nói thế nào |
|---|---|
| Dữ liệu giao dịch | Mô phỏng (seed 42); chỉ sản phẩm là dữ liệu thật của Tiki |
| Giá vốn | Ước tính theo nhóm danh mục; các cột liên quan có hậu tố `_est` |
| SCD2 giá, danh mục | Mock không có hành động đổi giá/danh mục; chỉ chứng minh bằng ca kiểm thử có kiểm soát |
| Bridge voucher | Dữ liệu thật chỉ có 1 voucher mỗi dòng, trọng số luôn = 1 |
| Lỗi để chứng minh cách ly | Là lỗi chèn có chủ đích vào một batch kiểm thử riêng |
| Hiệu năng | Đo trên dữ liệu nhân bản; partition chậm hơn khi quét cả năm |
| Snapshot-diff | Chỉ thấy trạng thái cuối mỗi batch; nhiều thay đổi trong một batch bị gộp |
