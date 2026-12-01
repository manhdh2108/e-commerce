# ETL và quá trình xây dựng kho dữ liệu — mô tả chi tiết

| | |
|---|---|
| Phạm vi | Toàn bộ đường đi của dữ liệu: OLTP (`mock_oltp`) + crawler Tiki → `raw` → `stg` → `dw` → `mart` |
| Mã nguồn | [dw/etl/extract.py](../dw/etl/extract.py) · [transform.py](../dw/etl/transform.py) · [load.py](../dw/etl/load.py) · [dw/sql/](../dw/sql/) |
| Cách viết | Mọi mô tả bám theo **mã đang chạy**; số liệu lấy từ [MASTER_BLUEPRINT.md](MASTER_BLUEPRINT.md) và [implementation/](implementation/README.md) (kho ở batch 7, dữ liệu đến 31/01/2026, mô phỏng vẫn chạy tiếp) |
| Tài liệu chi tiết hơn | [08a SCD](implementation/08a_tong-hop-scd.md) · [08b mini-dimension / bridge / cây](implementation/08b_mini-dimension_bridge_cay-danh-muc.md) · [M1](M1_KHAO_SAT_NGUON_CHU_DE_TICH_HOP.md) · [M2](M2_GRAIN_PHAN_TANG.md) · [M3](M3_THIET_KE_VAT_LY_STAR_SCHEMA.md) |

## Mục lục

1. [Bức tranh tổng thể](#1-bức-tranh-tổng-thể)
2. [Vòng đời một batch](#2-vòng-đời-một-batch)
3. [Giai đoạn Extract (B1)](#3-giai-đoạn-extract-b1)
4. [Giai đoạn Transform (B2)](#4-giai-đoạn-transform-b2)
5. [Xây dựng kho dữ liệu: mô hình và DDL](#5-xây-dựng-kho-dữ-liệu-mô-hình-và-ddl)
6. [Giai đoạn Load (B3–B4)](#6-giai-đoạn-load-b3b4)
7. [Các kỹ thuật nâng cao](#7-các-kỹ-thuật-nâng-cao)
8. [Đối soát, giao dịch và xử lý lỗi (B5)](#8-đối-soát-giao-dịch-và-xử-lý-lỗi-b5)
9. [Tầng Mart (B6)](#9-tầng-mart-b6)
10. [Kiểm chứng và số liệu](#10-kiểm-chứng-và-số-liệu)
11. [Giới hạn và giả định](#11-giới-hạn-và-giả-định)
12. [Cách chạy](#12-cách-chạy)

---

## 1. Bức tranh tổng thể

### 1.1. Vì sao cần ETL vào kho thay vì báo cáo thẳng trên OLTP

OLTP chỉ lưu **trạng thái hiện tại** (khi seller đổi hạng `Normal` → `Mall` thì giá trị cũ bị ghi đè), nên không trả lời được "doanh thu theo hạng seller **tại thời điểm bán**". Bốn lý do còn lại: khóa và mã không thống nhất giữa các hệ thống, grain khác nhau (ghép trực tiếp làm nhân đôi số liệu), truy vấn phân tích tranh tài nguyên với giao dịch, và dữ liệu của ngày đang chạy chưa chốt.

### 1.2. Nguồn

| Nguồn | Nội dung | Cách đọc |
|---|---|---|
| `mock_oltp` (PostgreSQL) | 6 hệ thống vận hành dùng chung một database, 33 bảng: catalog/seller, đơn hàng, kho, marketing, clickstream, tài chính | Role `dw_reader` chỉ có `SELECT`, phiên `READ ONLY`, snapshot `REPEATABLE READ` |
| Crawler Tiki (SQLite) | `product_raw`, `product_categories`: đường dẫn danh mục chi tiết của 3.532 sản phẩm thật | Mở `mode=ro` |

Chỉ **sản phẩm** là dữ liệu thật; mọi giao dịch (đơn, kho, quảng cáo…) do Mock Studio mô phỏng (seed 42).

### 1.3. Các lớp trong database `dwh`

```mermaid
flowchart LR
  subgraph SRC["Nguồn"]
    O[("mock_oltp<br/>33 bảng")]
    T[("Tiki SQLite")]
    M["Mock Studio API<br/>/api/overview → last_day"]
  end
  subgraph DWH["database dwh"]
    RAW["raw<br/>bất biến, 19 bảng<br/>+batch_id, extracted_at, row_hash"]
    STG["stg<br/>13 thực thể + map_*<br/>+dq_status"]
    DW["dw<br/>3 fact · 14 dimension · 2 bridge"]
    MART["mart<br/>8 MV + view KPI<br/>drill-across"]
    AUD["audit<br/>batch_log · batch_table_log<br/>dq_result · quarantine<br/>reconciliation · column_lineage"]
  end
  O -->|B1 Extract| RAW
  T --> RAW
  M -.watermark.-> RAW
  RAW -->|B2 Transform + DQ| STG
  STG -->|B3 Dimension / B4 Fact| DW
  DW -->|B6 Refresh| MART
  MART --> DASH["Dashboard Streamlit"]
  RAW -.-> AUD
  STG -.-> AUD
  DW -.-> AUD
```

| Schema | Vai trò | Quy tắc cứng |
|---|---|---|
| `raw` | Bản trích nguyên trạng từng batch | Trigger chặn `UPDATE`/`DELETE`/`TRUNCATE` (NV-01); nạp lại = batch mới |
| `stg` | Dữ liệu đã chuẩn hóa kiểu, ánh xạ mã, gắn cờ chất lượng | Làm mới theo batch; dựng lại được từ `raw` |
| `dw` | Mô hình chiều (galaxy schema) | Chỉ nhận dòng đạt kiểm tra; fact **không bao giờ DELETE** (trừ `fact_ad_spend` tính lại theo tháng) |
| `mart` | Tổng hợp cho báo cáo | Refresh **sau** khi batch SUCCESS |
| `audit` | Lịch sử nạp, lỗi, đối soát, từ điển | Ghi mọi batch, kể cả batch lỗi |

### 1.4. Phân quyền là một phần của kiến trúc

| Role | Quyền | Dùng bởi |
|---|---|---|
| `dw_reader` | Chỉ `SELECT` trên `mock_oltp` | Extract |
| `dw_etl` | Chủ sở hữu schema `raw/stg/dw/mart/audit` | Extract (ghi), Transform, Load |
| `dw_analyst` | Chỉ đọc `dw`, `mart`, `bench` | Dashboard, người phân tích |

DDL khởi tạo: [dw/sql/00_init/](../dw/sql/00_init/) (`001_database_roles.sql`, `002_source_grants.sql`, `003_schemas.sql`).

---

## 2. Vòng đời một batch

Một **batch** là một lần chạy ETL phủ một khoảng ngày mô phỏng đã hoàn tất `(watermark_from, watermark_to]`.

### 2.1. Watermark

- `watermark_to` = `last_day` do Mock Studio báo qua API (engine chỉ chốt một ngày **sau khi** tồn kho cuối ngày xong, nên ngày đó không còn thay đổi). Extract từ chối `--until` vượt `last_day` (quy tắc TV-05: không đọc ngày chưa hoàn tất).
- `watermark_from` = `watermark_to` của batch `SUCCESS` gần nhất; batch đầu tiên dùng `INITIAL_WATERMARK = 2025-12-31` ([config.py](../dw/etl/config.py)).
- Chỉ batch `SUCCESS` mới làm mốc cho batch kế tiếp; Load từ chối nạp batch có `watermark_from` lệch mốc (tránh nạp lẫn batch cũ hoặc không liên tục).

### 2.2. Máy trạng thái

```mermaid
stateDiagram-v2
  [*] --> RUNNING: Extract mở batch (commit ngay)
  RUNNING --> EXTRACTED: raw ghi nguyên khối
  EXTRACTED --> TRANSFORMED: stg + DQ + kiểm đếm RC-07 đạt
  TRANSFORMED --> SUCCESS: B3+B4+B5 trong 1 transaction, đối soát đạt
  RUNNING --> FAILED: lỗi Extract
  EXTRACTED --> FAILED: lỗi Transform
  TRANSFORMED --> FAILED: đối soát không đạt → rollback
  FAILED --> TRANSFORMED: chạy lại với --batch (raw bất biến nên còn nguyên)
  SUCCESS --> SUCCESS: load --reload (kiểm thử idempotent)
```

`audit.batch_log` được `INSERT` và **commit trước khi trích dữ liệu**, nhờ đó batch lỗi vẫn có dòng để ghi `FAILED` và thông báo lỗi.

### 2.3. Các bước B0–B7

```mermaid
flowchart LR
  B0["B0 Mở batch<br/>batch_log = RUNNING"] --> B1["B1 Extract<br/>OLTP → raw"] --> B2["B2 Transform<br/>raw → stg, DQ, quarantine"]
  B2 --> TX
  subgraph TX["MỘT transaction"]
    B3["B3 Dimension<br/>SCD1/2/3, mini-dim, cây"] --> B4["B4 Fact + Bridge"] --> B5{"B5 Đối soát<br/>RC-01..07 · SCD-01/02"}
  end
  B5 -- đạt --> B6["B6 Refresh mart<br/>(sau commit)"] --> B7["B7 SUCCESS"]
  B5 -- không đạt --> F["Rollback → FAILED<br/>mart giữ bản cũ"]
```

Điều phối bằng shell: `bash dw/etl/run.sh extract | transform | load` ([run.sh](../dw/etl/run.sh)); log JSON thêm vào `data/logs/etl.log`.

### 2.4. Mỗi bước làm những việc gì (đọc phần này trước)

Ba lệnh chạy ứng với ba file: `extract.py` làm B0–B1, `transform.py` làm B2, `load.py` làm B3–B6. Bảng dưới là bản tóm tắt; các mục 3, 4, 6 mô tả sâu hơn.

| Bước | Đọc từ | Ghi vào | Ghi dấu vết ở | Khi lỗi |
|---|---|---|---|---|
| B0 Mở batch | API mock (`last_day`), `audit.batch_log` | `audit.batch_log` (RUNNING) | `batch_log` | Không có gì để làm thì thoát, không tạo batch |
| B1 Extract | `mock_oltp`, Tiki SQLite | `raw.*` | `batch_table_log` (EXTRACT) | Batch `FAILED`; `raw` không có dòng dở dang |
| B2 Transform | `raw.*`, `map_*.csv` | `stg.*` | `dq_result`, `quarantine`, `batch_table_log` (TRANSFORM) | Batch `FAILED`; `raw` còn nguyên, chạy lại được |
| B3 Load dimension | `stg.*` | `dw.dim_*`, bridge | `batch_table_log` (LOAD), `quarantine` (DQ-23) | Rollback cả B3–B5 |
| B4 Load fact | `stg.*`, `dw.dim_*` | `dw.fact_*` | `batch_table_log` (LOAD) | Rollback cả B3–B5 |
| B5 Đối soát | `stg.*`, `dw.*` | không ghi vào `dw` | `audit.reconciliation` | Một kiểm tra sai thì rollback cả B3–B5 |
| B6 Refresh mart | `dw.*` | `mart.mv_*` | `mart.refresh_status` | Không hủy batch; mart giữ bản cũ, đánh dấu "dữ liệu cũ" |

#### B0 — Mở batch (`extract.py`, đầu hàm `main`)

1. Gọi `GET /api/overview` của Mock Studio để lấy `last_day`, tức ngày mô phỏng mới nhất đã hoàn tất.
2. Xác định cửa sổ: `watermark_to` = `--until` hoặc `last_day`; `watermark_from` = `watermark_to` của batch `SUCCESS` gần nhất (lần đầu: 31/12/2025).
3. Nếu `watermark_from >= watermark_to` thì in `nothing_to_do` và thoát. Nếu `--until` vượt `last_day` thì từ chối.
4. `INSERT` một dòng `audit.batch_log` trạng thái `RUNNING` và **commit ngay**, để lỗi về sau vẫn có dòng ghi `FAILED`.

#### B1 — Extract (`extract.py`): chép nguyên trạng nguồn vào `raw`

1. Mở kết nối đọc nguồn ở chế độ `REPEATABLE READ`, `READ ONLY`, rồi lấy `now()` làm `extracted_at` chung cho cả batch.
2. Với **từng bảng** trong 18 bảng nguồn (`SPEC`), theo thứ tự:
   1. Đọc danh sách cột và kiểu từ `information_schema` của nguồn.
   2. Tạo `raw.<bảng>` nếu chưa có (3 cột kỹ thuật + cột nguồn); thêm cột nếu nguồn có cột mới; gắn trigger chặn sửa/xóa.
   3. Ghép câu `SELECT` chèn thêm `batch_id`, `extracted_at`, `md5(dòng)`, với điều kiện lọc theo chế độ FULL / WINDOW / PARENT.
   4. Chép bằng `COPY` từ nguồn sang đích (streaming).
   5. Đếm số dòng và tính checksum, ghi `audit.batch_table_log` (stage EXTRACT).
3. Đóng snapshot nguồn, rồi đọc crawler Tiki (đường dẫn danh mục) vào `raw.tiki_product_category`.
4. `ANALYZE` toàn bộ bảng `raw` vừa nạp.
5. Đặt batch `EXTRACTED` và **commit một lần**. Đến lúc này mới có dữ liệu `raw` của batch.

Extract không sửa, không lọc lỗi, không đổi tên cột. Việc duy nhất nó "quyết định" là lấy dòng nào (cửa sổ ngày) và gắn dấu vết.

#### B2 — Transform (`transform.py`): làm sạch, chuẩn hóa, kiểm tra, cách ly

Thao tác chung ở đầu:

1. Chọn batch `EXTRACTED` mới nhất (hoặc `--batch N`); kiểm tra trạng thái cho phép.
2. Xóa kết quả Transform cũ của batch (nếu chạy lại): `stg`, `quarantine`, `dq_result`, `batch_table_log (TRANSFORM)`.
3. `ANALYZE` các bảng `raw` lớn.
4. Nạp 4 file ánh xạ vào `stg.map_channel`, `map_province`, `map_gender`, `map_cost_ratio`.

Sau đó chạy **13 thực thể theo thứ tự cố định**: `category → product → seller → customer → channel → payment_method → warehouse → promotion → campaign → order_item_promotion → order_item_sales → inventory_daily → ad_spend_daily`. Thứ tự này có lý do: `product` cần cây danh mục (`root_id`) nên `category` đi trước; `order_item_sales` kiểm tra sản phẩm và kênh có trong `stg` (DQ-04) nên đi sau `product` và `channel`; `order_item_sales` dùng tổng voucher nên đi sau `order_item_promotion`.

Với **mỗi thực thể** (`run_entity`), lặp đúng 8 việc:

1. **Chuẩn hóa:** chạy câu `SELECT` của thực thể để ép kiểu, `trim`, ánh xạ mã qua `map_*`, tích hợp khóa, tính cột dẫn xuất (hash SCD, `unit_cost_est`, `weighting_factor`, `date_key`…), kết quả vào bảng tạm kèm `row_number()` theo khóa nghiệp vụ.
2. **Kiểm tra:** với từng quy tắc DQ, đếm số dòng vi phạm, ghi `audit.dq_result`.
3. **Cách ly:** dòng vi phạm quy tắc ERROR (hoặc WARN) được chép nguyên vào `audit.quarantine` kèm `rule_code`, `reason`, `payload`.
4. **Khử trùng:** các dòng trùng khóa nghiệp vụ (`rn > 1`) bị loại, ghi DQ-07, giữ bản mới nhất.
5. **Ghi `stg`:** chỉ các dòng không có lỗi ERROR và `rn = 1`; dòng có WARN vào với `dq_status = 'WARN'`, còn lại `'VALID'`.
6. **Kiểm đếm:** đọc = ghi + cách ly + trùng, nếu lệch thì dừng với `RuntimeError`.
7. **Kiểm ngưỡng:** nếu tỷ lệ cách ly > 5% thì dừng với `RuntimeError`.
8. **Ghi log:** `audit.batch_table_log (TRANSFORM)` với số dòng hợp lệ / cảnh báo / cách ly / trùng.

Hai bước riêng chen vào: sau `category` chạy `post_category` (điền gốc, đường dẫn, kiểm chu trình DQ-14); sau `inventory_daily` chạy `post_inventory` (DQ-18: tồn hôm nay có khớp tồn hôm qua + biến động không).

Cuối cùng ghi `RC-07` (tổng đọc = tổng ghi + cách ly + trùng), đặt batch `TRANSFORMED` và commit. Toàn bộ B2 nằm trong **một** transaction.

#### B3 — Load dimension (`load.py`, `run_load`)

Theo đúng thứ tự:

1. **`dim_category`** (SCD1) rồi **`bridge_category_hierarchy`**: upsert nút, gán cha và gốc, xóa và dựng lại bảng đóng.
2. **Bốn dimension nhỏ** `channel`, `payment_method`, `warehouse`, `promotion`, rồi `campaign`: upsert, chỉ ghi khi có thay đổi.
3. **Ba dimension SCD2** `product`, `seller`, `customer`, mỗi dimension làm 5 việc: thêm khóa mới (phiên bản đầu, `valid_from = 1900-01-01`); ghi đè cột SCD1 trên mọi phiên bản; phân loại thay đổi SCD2 thành *đến muộn / cùng ngày / bình thường*; đóng phiên bản cũ; mở phiên bản mới.
4. **`dim_seller_tier_t3`** (SCD3): khi hạng đổi thì dồn hạng cũ sang `previous_tier`.

Mỗi dimension ghi một dòng `batch_table_log (LOAD)`: số đọc, số mới, số phiên bản mở/đóng, số bị cách ly DQ-23.

#### B4 — Load fact (`load.py`)

**`fact_order_item`:**
1. Tạo nhóm voucher mới trong `dim_promotion_group`, thêm dòng `bridge_promotion_group`.
2. Dựng bảng tạm: với mỗi dòng bán, tra khóa `product`, `seller`, `customer` theo **ngày hoàn tất**, tra khóa kênh, thanh toán, chiến dịch, nhóm voucher; gán `-1` / `0` khi không có hoặc không tra được; tính hoa hồng, giá vốn, biên lãi ước tính.
3. Upsert vào fact theo khóa nghiệp vụ (mới thì chèn, đã có thì cập nhật).
4. Chạy `PROFILE_SQL` để gán `customer_profile_key` (mini-dimension) từ lịch sử mua trước ngày giao dịch.

**`fact_inventory_snapshot`:** tra khóa sản phẩm theo ngày tồn kho, tra kho, tính `inventory_value_est`, upsert theo `(ngày, sản phẩm, kho)`.

**`fact_ad_spend`:** hợp nhất các dòng ngày của batch này và các batch trước, xóa các tháng bị chạm tới và dựng lại trọn tháng.

#### B5 — Đối soát (`reconcile`)

Chạy ngay sau B4, trong cùng transaction, 15 kiểm tra: so tổng tiền và số dòng giữa `stg` và fact (RC-01/02), tổng trọng số bridge (RC-03), tồn kho (RC-04), chi phí quảng cáo (RC-05), khóa ngoại mồ côi (RC-06), và SCD không chồng lấn / đúng một phiên bản hiện hành (SCD-01/02). Một kiểm tra sai thì ném lỗi và rollback toàn bộ B3–B5. Đạt hết thì ghi `audit.reconciliation`, đặt batch `SUCCESS`, commit.

#### B6 — Refresh mart (sau commit)

`mart.refresh_all(batch_id)` làm mới 8 materialized view bằng `REFRESH … CONCURRENTLY`, mỗi cái ghi một dòng `mart.refresh_status`. Việc này diễn ra **sau** commit nên nếu lỗi thì batch vẫn `SUCCESS`, chỉ có `mart_stale = true`.

### 2.5. Ví dụ: một dòng đơn hàng đi qua các bước

Số liệu dưới đây là **ví dụ minh họa**, không phải dòng có thật trong kho. Giả sử có đơn **#1001**, đặt 10/01, hoàn tất 12/01, một dòng hàng: sản phẩm có SKU `ABC`, seller **9455** (đang hạng `Normal`), khách vãng lai (không có `customer_id`), thanh toán COD, 2 cái, đơn giá 100.000, giảm voucher 10.000.

| Bước | Dòng này trở thành |
|---|---|
| **Nguồn** | `orders`: `order_status = Completed`, `completed_at = 2026-01-12 15:30`. `order_items`: `quantity = 2`, `unit_price = 100000`, `discount_amount = 10000`, `net_amount = 190000`, `item_status = Fulfilled` |
| **B1 Extract** | Batch có cửa sổ gồm 12/01 nên đơn thuộc `ORDERS_IN_WINDOW`. Một dòng ở `raw.orders`, một ở `raw.order_items`, mỗi dòng có `batch_id`, `extracted_at`, `row_hash`. Dữ liệu y nguyên, không sửa |
| **B2 Transform** | `order_item_sales`: `date_key = 20260112`, `order_date_key = 20260110`, `gross_amount = 200000`, `commission_amount = round(190000 × tỷ lệ, 2)`. Kiểm tra: `quantity > 0`, `net = gross − discount` (190.000 = 200.000 − 10.000), tổng voucher = giảm giá dòng, sản phẩm và kênh có trong `stg`. Đạt hết thì vào `stg.order_item_sales` với `dq_status = 'VALID'`. Nếu `net_amount` ghi 150.000 thì DQ-03 vi phạm, dòng vào `audit.quarantine` với `payload` đầy đủ và **không** vào `stg` |
| **B3 Dimension** | `dim_seller` đã có hai phiên bản của 9455 (ví dụ `Normal` đến 24/01, `Mall` từ 25/01); các nhóm voucher và dimension liên quan đã sẵn sàng |
| **B4 Fact** | Ngày hoàn tất 12/01 nằm trong `[valid_from, valid_to)` của phiên bản `Normal` nên `seller_key` trỏ phiên bản `Normal`. `customer_key = -1` (khách vãng lai). `payment_method_key` theo COD. `promotion_group_key` trỏ nhóm của voucher kia. Upsert vào `fact_order_item_202601` với khóa `(20260112, 'mock_oltp', 1001, 1)`. `customer_profile_key = -1` |
| **B5 Đối soát** | Dòng này góp 190.000 vào cả hai vế của RC-01 (Σ `net` ở `stg` = Σ `net_revenue` ở fact) và 1 vào RC-02 |
| **B6 Mart** | 190.000 được cộng vào `mv_sales_day_product` (ngày 12/01), `mv_sales_month_seller_tier` (hạng lúc bán = `Normal`) và các MV tháng khác |
| **Sau này** | Ngày 25/01 seller đổi sang `Mall`: fact của đơn #1001 **không bị sửa**, vẫn trỏ phiên bản `Normal`. Nếu 14/01 khách trả hàng, batch sau upsert lại đúng dòng này với `is_returned = true` |

Ví dụ trên cũng cho thấy phân vai giữa các bước: Extract quyết định *lấy dòng nào*, Transform quyết định *dòng nào đủ sạch và nó trông thế nào*, Load quyết định *nó nối vào dimension phiên bản nào*, đối soát bảo đảm *tổng tiền không lệch*, còn mart chỉ *gom lại*.

---

## 3. Giai đoạn Extract (B1)

Mã: [extract.py](../dw/etl/extract.py). Đầu ra: `raw.*` của batch + `audit.batch_table_log` (stage `EXTRACT`).

### 3.1. Đọc trong một snapshot nhất quán

Toàn bộ bảng nguồn được đọc trong **một** transaction `REPEATABLE READ READ ONLY`. Dù engine mock vẫn ghi vào OLTP, mọi bảng đều thấy cùng một thời điểm, nên `orders` và `order_items` không bao giờ lệch nhau.

### 3.2. Ba chế độ trích xuất (bảng `SPEC`)

| Chế độ | Bảng | Điều kiện | Lý do |
|---|---|---|---|
| **FULL** | `products`, `categories`, `sellers`, `customers`, `channels`, `payment_methods`, `warehouses`, `marketing_campaigns`, `promotions`, `seller_commission_rates` | Không lọc | Dimension nhỏ; cần toàn bộ để **so snapshot** phát hiện thay đổi SCD |
| **WINDOW** | `orders`, `returns`, `inventory_daily_balance`, `inventory_movements`, `ad_spend_logs` | Theo `created_at`/`updated_at`/`completed_at`/`cancelled_at`, `movement_date`, `balance_date`, `log_date` trong `(watermark_from, watermark_to]` | Bảng giao dịch: chỉ lấy phần mới |
| **PARENT** | `order_items`, `payments`, `order_item_promotions` | Theo khóa cha: `order_id IN (đơn trong cửa sổ)` | Bảng con không có cột thời gian; lấy theo đơn cha để dòng hàng luôn đi cùng đơn |

**Đơn "nằm trong cửa sổ"** (`ORDERS_IN_WINDOW`) được định nghĩa rộng có chủ đích: đơn tạo, cập nhật, hoàn tất hoặc hủy trong cửa sổ, **cộng** đơn có payment hoặc return phát sinh trong cửa sổ. Phần bổ sung này sinh ra từ một lỗi thật phát hiện ở bước Transform: payment COD thu **sau** ngày hoàn tất không làm đổi `orders.updated_at`, nên nếu chỉ lọc theo đơn thì phương thức thanh toán đến muộn bị bỏ sót.

Hệ quả thiết kế: vì đơn hoàn tất 2–6 ngày sau khi đặt, một batch luôn trích cả đơn đặt từ vài ngày trước.

#### Cửa sổ watermark: lọc theo cột ngày như thế nào

Watermark là **ngày** (không phải giờ). Từ `watermark_from` (`frm`) và `watermark_to` (`until`), Extract sinh 4 mốc dùng trong mọi điều kiện lọc:

| Biến | Giá trị | Dùng cho cột kiểu |
|---|---|---|
| `{F}` | `frm + 1 ngày, 00:00:00` | timestamp, **gồm** (`>=`) |
| `{T}` | `until + 1 ngày, 00:00:00` | timestamp, **không gồm** (`<`) |
| `{DF}` | `frm` | date, **không gồm** (`>`) |
| `{DT}` | `until` | date, **gồm** (`<=`) |

Hai cách viết là một cửa sổ: các ngày `frm+1 … until`, nửa mở ở đầu. Ngày `frm` đã được batch trước nạp, ngày `until` thuộc batch này. Batch kế tiếp lấy `frm' = until`, nên **không chồng lấn và không hở** giữa hai batch.

**Ví dụ.** Batch trước kết thúc `2026-01-12`, mock báo `last_day = 2026-01-25` (khớp batch 5 trong nhật ký). Khi đó:

```text
frm = 2026-01-12      until = 2026-01-25
{F}  = '2026-01-13 00:00:00'      {T}  = '2026-01-26 00:00:00'
{DF} = '2026-01-12'               {DT} = '2026-01-25'
```

| Bảng | Cột lọc | Điều kiện thực tế với ví dụ trên | Kiểu cột |
|---|---|---|---|
| `inventory_daily_balance` | `balance_date` | `balance_date > '2026-01-12' AND balance_date <= '2026-01-25'` | date |
| `ad_spend_logs` | `log_date` | `log_date > '2026-01-12' AND log_date <= '2026-01-25'` | date |
| `inventory_movements` | `movement_date` | `movement_date >= '2026-01-13 00:00' AND movement_date < '2026-01-26 00:00'` | timestamp |
| `returns` | `requested_at`, `approved_at`, `received_at`, `refunded_at` | **một trong bốn** cột nằm trong `[F, T)` | timestamp |
| `orders` | `created_at`, `updated_at`, `completed_at`, `cancelled_at` | **một trong bốn** cột nằm trong `[F, T)`, hoặc đơn có payment / return phát sinh trong cửa sổ | timestamp |

Ba mức trích xuất, xếp theo cách chọn dòng:

1. **Mức theo cột ngày của chính bảng (WINDOW):** `inventory_*`, `ad_spend_logs`, `returns`, `orders`. Bảng giao dịch có cột thời gian thì lọc thẳng trên cột đó.
2. **Mức theo bảng cha (PARENT):** `order_items`, `payments`, `order_item_promotions` không có cột ngày để lọc, nên lấy `WHERE order_id IN (các đơn của cửa sổ)`. Dòng hàng luôn đi cùng đơn, nên không có dòng hàng mồ côi.
3. **Mức toàn bộ (FULL):** mọi dimension. Không lọc theo ngày vì bước SCD cần **so cả snapshot** với phiên bản hiện hành để phát hiện thay đổi.

Một số điểm cần nắm khi dùng cột ngày làm watermark:

- **Một đơn có thể được trích nhiều lần qua nhiều batch.** Đơn đặt 10/01 trích ở batch có 10/01, rồi trích lại ở batch có ngày hoàn tất, hoặc ngày trả hàng, vì `updated_at` / `completed_at` rơi vào cửa sổ mới. Mỗi lần là một bản trong `raw` với `batch_id` khác (`raw` giữ mọi bản). Việc chọn bản nào là việc của Load: upsert theo khóa nghiệp vụ nên chỉ còn một dòng trong fact.
- **Không phải mọi thay đổi đều cập nhật `orders.updated_at`.** Payment COD thu sau ngày hoàn tất không làm đổi `updated_at`, nên điều kiện lọc phải thêm `payments.transaction_time` và các cột ngày của `returns`. Nếu chỉ lọc theo `orders`, các thay đổi này bị bỏ sót.
- **Watermark không được lưu ở một bảng riêng.** `frm` được suy ra từ `max(watermark_to)` của các batch `SUCCESS` trong `audit.batch_log`. Batch lỗi không làm watermark dịch chuyển, nên lần chạy sau trích lại đúng cửa sổ đó (với `batch_id` mới).
- **`until` bị chặn bởi `last_day` của mock.** Ngày đang chạy dở chưa có dữ liệu cuối ngày ổn định, nên cửa sổ không bao giờ chạm tới nó (quy tắc TV-05).
- **Ép cửa sổ bằng tham số:** `extract --from 2026-01-12 --until 2026-01-20` cho phép trích một đoạn tùy chọn (dùng khi chạy lại hoặc kiểm thử); không truyền thì dùng mặc định như trên.

### 3.3. `raw` bất biến và có dấu vết

- Mỗi bảng `raw.<tên>` = 3 cột kỹ thuật (`batch_id`, `extracted_at`, `row_hash = md5(dòng nguồn)`) + **đúng các cột nguồn với kiểu nguồn**. Cột mới ở nguồn được tự thêm (`ADD COLUMN IF NOT EXISTS`).
- `protect_raw` gắn hai trigger: `BEFORE UPDATE OR DELETE` (từng dòng) và `BEFORE TRUNCATE`, cùng gọi `raw.forbid_mutation()` để `RAISE EXCEPTION`. Chặn ở mức database, **kể cả chủ sở hữu bảng**, nên không có đường tắt vô tình sửa dữ liệu gốc.
- Sao chép bằng `COPY … TO STDOUT` → `COPY … FROM STDIN` (stream, không qua bộ nhớ ứng dụng).
- Mỗi bảng ghi `audit.batch_table_log`: số dòng và **checksum** = `md5(string_agg(row_hash ORDER BY khóa))`. Nạp lại cùng mốc cho checksum trùng (19/19 bảng, kiểm thử T7) — bằng chứng Extract tái lập được.
- Cuối cùng `ANALYZE` mọi bảng `raw` để Transform có thống kê (tránh kế hoạch nested loop sai khi raw vừa tăng mạnh).

### 3.4. Nguồn crawler Tiki

`extract_crawler` đọc `primary_category_path` (từ `raw_json`), cặp gốc/lá và tên danh mục vào `raw.tiki_product_category`. Đây là nguồn duy nhất có **cây danh mục nhiều cấp** (OLTP `categories` chỉ có 2 cấp); xem quy tắc IR-04 ở §4.4.

### 3.5. Tính toàn vẹn của chính Extract

`raw` của batch được commit **nguyên khối** (all-or-nothing). Lỗi giữa chừng thì không có `raw` dở dang; `batch_log` chuyển `FAILED` với thông báo `EXTRACT: …`.

---

## 4. Giai đoạn Transform (B2)

Mã: [transform.py](../dw/etl/transform.py). Đầu vào `raw.*` của một batch `EXTRACTED`; đầu ra `stg.*`, `audit.dq_result`, `audit.quarantine`. Toàn bộ là **SQL set-based**; Python chỉ điều phối và ghi audit.

### 4.1. Một bộ máy chung cho mọi thực thể

Mỗi thực thể được khai báo bằng `entity(tên, bảng nguồn, khóa, thứ tự, SELECT chuẩn hóa, danh sách quy tắc DQ)`. Hàm `run_entity` chạy cùng một quy trình:

```mermaid
flowchart TD
  A["SELECT chuẩn hóa<br/>(ép kiểu, map_*, tích hợp khóa, cột dẫn xuất)"] --> B["Bảng tạm tmp_x<br/>+ row_number() theo khóa nghiệp vụ"]
  B --> C["Đánh giá từng quy tắc DQ<br/>→ audit.dq_result"]
  C --> D{"Vi phạm?"}
  D -- "ERROR" --> E["Ghi audit.quarantine<br/>(rule_code, reason, payload jsonb)<br/>và LOẠI khỏi stg"]
  D -- "WARN" --> F["Ghi quarantine (severity WARN)<br/>nhưng GIỮ, dq_status = 'WARN'"]
  B --> G["Khử trùng: rn > 1<br/>→ DQ-07 WARN, giữ bản mới nhất"]
  E --> H["INSERT stg.x (rn = 1, không lỗi)"]
  F --> H
  G --> H
  H --> I{"Kiểm đếm T10:<br/>đọc = ghi + cách ly + trùng ?"}
  I -- "lệch" --> X["RuntimeError → rollback"]
  I -- "khớp" --> J["audit.batch_table_log (TRANSFORM)"]
```

Chi tiết quan trọng:

- Biểu thức quy tắc bọc `coalesce((…), false)` — giá trị NULL không bị coi là vi phạm ngầm.
- `payload = to_jsonb(dòng)` được lưu nguyên vào quarantine: có thể xem lại **chính xác dòng bị loại** và lý do, không mất dữ liệu.
- Bảng tạm được `ANALYZE` ngay sau khi tạo (autovacuum không phân tích bảng tạm).
- **Ngưỡng cách ly** (`--max-quarantine-ratio`, mặc định 5%): thực thể nào vượt ngưỡng thì cả batch `FAILED` — dữ liệu quá bẩn thì không nên nạp lặng lẽ.
- Chạy lại cùng batch: xóa `stg`, `quarantine`, `dq_result`, `batch_table_log(TRANSFORM)` của batch rồi làm lại (stg không bất biến; raw thì có).
- Mappings (`dw/etl/mappings/*.csv`) được nạp lại vào `stg.map_*` đầu mỗi lần Transform.

### 4.2. Mười bước T1–T10 của Transform

| Bước | Việc | Nơi thực hiện |
|---|---|---|
| T1 | Profiling nguồn (đo trước khi thiết kế quy tắc) | [05_profiling/](../dw/sql/05_profiling/) |
| T2 | Ép kiểu, làm sạch chuỗi (`trim`, gộp khoảng trắng), `numeric(18,2)` | `SELECT` của từng entity |
| T3 | Chuẩn hóa giá trị bằng `stg.map_*` (kênh, tỉnh, giới tính, tỷ lệ giá vốn) | `LEFT JOIN stg.map_*` |
| T4 | Tích hợp khóa (IR-01..): sku → product_id, order_code → order_id… | `SELECT` của entity |
| T5 | Cột dẫn xuất: measure, hash SCD, `effective_date`, trọng số bridge | `SELECT` của entity |
| T6 | Kiểm tra DQ → `audit.dq_result` | `run_entity` |
| T7 | Cách ly dòng ERROR → `audit.quarantine` | `run_entity` |
| T8 | Khử trùng lặp theo khóa nghiệp vụ | `row_number() … rn > 1` |
| T9 | Chuẩn bị hash SCD (`scd1_hash`, `scd2_hash`) | `SELECT` của product/seller/customer |
| T10 | Kiểm đếm: đọc = hợp lệ + cảnh báo + cách ly + trùng | `run_entity` + RC-07 |

### 4.3. Mười ba thực thể và việc chuẩn hóa của từng thực thể

| Thực thể (`stg.`) | Nguồn | Chuẩn hóa / dẫn xuất chính |
|---|---|---|
| `category` | `raw.tiki_product_category` + `raw.categories` | Dựng cây cha–con từ đường dẫn Tiki (xem §4.4); sau đó `post_category` điền `root_id`, `path_ids`, `path_names`, `is_leaf` bằng CTE đệ quy |
| `product` | `raw.products` | `trim`/gộp khoảng trắng; thương hiệu rỗng → `'Không rõ thương hiệu'`; `discount_rate/100` (IR-10); **`unit_cost_est = round_1000(giá × cost_ratio)`** tra theo danh mục gốc (nguồn `cost_price` rỗng toàn bộ); `scd1_hash`, `scd2_hash`, `effective_date` |
| `seller` | `raw.sellers` | Tỉnh → `province_code/region` qua `map_province`; che SĐT (`090****123`), email chỉ giữ tên miền; hash SCD |
| `customer` | `raw.customers` | Như seller + giới tính qua `map_gender` (thiếu → `'U'`), `age_band` tính tại 01/01/2026 (thiếu → `'Không rõ'`) |
| `channel` | `raw.channels` | Gắn `marketing_code` từ `map_channel` |
| `payment_method`, `warehouse`, `promotion`, `campaign` | bảng cùng tên | Kiểm danh mục; kho → tỉnh chuẩn; voucher → `funded_by = Seller/Platform`; chiến dịch → `target_channel_id` qua `map_channel` |
| `order_item_promotion` | `raw.order_item_promotions` + `order_items` | Tính **`weighting_factor = round(applied_discount / Σ applied_discount của dòng, 6)`** và `group_signature` (xem §7.5) |
| `order_item_sales` | `order_items` + `orders` + `payments` | Nguồn của `Fact_Order_Item`. Lọc `order_status = 'Completed'` và `item_status ∈ {Fulfilled, Returned}`; `date_key` = **ngày hoàn tất**, `order_date_key` = ngày đặt; chọn 1 payment ưu tiên `Success` rồi mới nhất; dẫn xuất `list_amount`, `gross_amount`, `commission_amount`, `is_returned` |
| `inventory_daily` | `inventory_daily_balance` + `inventory_movements` | `LEFT JOIN products ON sku` (IR-01); gộp biến động theo loại Import/Sale/Return/Adjustment; `quantity_available = on_hand − reserved`; `stockout_flag` |
| `ad_spend_daily` | `ad_spend_logs` | Kênh qua `map_channel` (IR-03); `month_key`; đính kèm thời gian chạy chiến dịch để kiểm DQ-20 |

Điểm tinh tế: đơn hoàn tất **trong ngày chưa chốt** (`completed_at ≥ T`) bị loại khỏi batch này và được nhận ở batch sau — đây là cách thực thi "DQ-06 ngoài cửa sổ = hoãn", không phải cách ly.

### 4.4. Quy tắc tích hợp (Integrated) — giải quyết xung đột giữa hệ thống

| Mã | Xung đột ở nguồn | Cách ETL chuẩn hóa |
|---|---|---|
| IR-01 | Kho dùng `sku`, đơn hàng dùng `product_id` | Khóa chuẩn `product_id`; `inventory_daily` join `products ON sku`; SKU lạ → `product_id IS NULL` → DQ-04 cách ly |
| IR-02 | Vận chuyển dùng `order_code`, nơi khác `order_id` | Chuẩn về `order_id` qua `orders.order_code`; `order_code` giữ lại làm degenerate dimension |
| IR-03 | Mã kênh khác nhau: `WEB` (marketing), `Web` (bảng kênh), `MOBILE_APP`/`LIVE` (tài liệu) | [map_channel.csv](../dw/etl/mappings/map_channel.csv) nhận mọi biến thể → `Web`/`App`/`Livestream`; mã lạ → DQ-04 |
| IR-04 | Danh mục ở 3 nơi, độ sâu khác nhau (OLTP 2 cấp, Tiki 3–5 cấp) | Danh mục chuẩn = `products.category_id`. Cây dựng từ `primary_category_path` của Tiki: **bỏ 2 nút đầu `1/2`** (gốc hệ thống Tiki), **cắt tại danh mục OLTP** → 77 nút, sâu 2–4 cấp |
| IR-05 | 53% đơn là khách vãng lai (`customer_id` NULL) | `customer_key = -1` ("Khách vãng lai"); không tra được = `0` |
| IR-06 | Tiền `numeric(24,6)` có phần lẻ do phân bổ giảm giá | `numeric(18,2)`; đối soát trước khi làm tròn tổng |
| IR-07 | Thời gian không múi giờ | Giữ nguyên, quy ước UTC+7 |
| IR-08 | Tỉnh/thành là chuỗi tự do ở 4 bảng ("Ha Noi", "TP. Hà Nội", "Thành phố Hà Nội"…) | [map_province.csv](../dw/etl/mappings/map_province.csv) (57 dòng): tên → `province_code` + vùng (34 tỉnh) |
| IR-09 | Thuộc tính khách thiếu (giới tính 15%, ngày sinh 26%) | `gender='U'`, `age_band='Không rõ'`; **không loại khách** |
| IR-10 | `discount_rate` là phần trăm, `commission_rate` là tỷ lệ | Chuẩn mọi tỷ lệ về 0–1 |

### 4.5. Hai mẫu chuẩn hóa đáng chú ý

**Giá vốn ước tính (giả định có ghi rõ).** Nguồn `cost_price` rỗng toàn bộ, nên:

```sql
unit_cost_est = round(price * coalesce(cr.cost_ratio, cr0.cost_ratio) / 1000) * 1000
```

`cost_ratio` tra từ [map_cost_ratio.csv](../dw/etl/mappings/map_cost_ratio.csv) theo nhóm danh mục gốc (G1 công nghệ ≈ 0,87; G2 điện tử ≈ 0,775; G3 thời trang ≈ 0,5…), danh mục không có trong bảng dùng dòng `root_category_id = 0` làm mặc định. Mọi measure phụ thuộc giá vốn mang hậu tố **`_est`** (`cost_amount_est`, `gross_margin_est`, `inventory_value_est`) để người đọc biết đây là ước tính. DQ-10 cảnh báo khi giá vốn vượt 98% giá bán.

**Cây danh mục.** CTE `prod → cut → edge → nodes` tách mảng đường dẫn, cắt tại danh mục OLTP, sinh cạnh cha–con bằng `unnest … WITH ORDINALITY`. Tên nút lấy theo thứ tự ưu tiên: `categories.category_name` → tên nút cuối của crawler (chỉ khi nút cuối chính là danh mục OLTP) → tên tạm `'Danh mục <id>'` (cảnh báo DQ-12; 28 nút trung gian ở trạng thái này). `post_category` dùng CTE đệ quy đi ngược lên gốc; DQ-14 dừng ETL nếu phát hiện chu trình hoặc nút không về được gốc.

### 4.6. Danh mục quy tắc chất lượng dữ liệu (DQ)

Có **22 quy tắc DQ ở Transform** (DQ-01..DQ-22) và **DQ-23 ở Load**. DQ-06 được thực thi bằng cách *hoãn sang batch sau*, nên `audit.dq_result` ghi kết quả của 21 quy tắc.

| Mã | Mức | Kiểm tra | Áp dụng cho |
|---|---|---|---|
| DQ-01 | ERROR | Thiếu khóa/trường bắt buộc | mọi thực thể |
| DQ-02 | ERROR | Số lượng/tiền âm hoặc bằng 0 | order_item_sales |
| DQ-03 | ERROR | `net ≠ quantity × unit_price − discount` (sai số 0,01) | order_item_sales |
| DQ-04 | ERROR | Không ánh xạ được (SKU lạ, kênh lạ, tỉnh lạ, hạng ngoài danh mục…) | product, seller, customer, channel, warehouse, campaign, order_item_sales, inventory_daily, ad_spend_daily |
| DQ-05 | ERROR | Đơn `Completed` thiếu `completed_at` | order_item_sales |
| DQ-06 | — | Ngoài cửa sổ → **hoãn** sang batch sau | order_item_sales (lọc `< T`) |
| DQ-07 | WARN | Trùng khóa nghiệp vụ trong batch — giữ bản mới nhất | mọi thực thể |
| DQ-08 | WARN | SĐT/email sai định dạng | seller, customer |
| DQ-09 | ERROR | Giá niêm yết không dương | product |
| DQ-10 | WARN | Giá vốn ước tính > 98% giá bán | product |
| DQ-11 | WARN | Giá niêm yết < giá bán | order_item_sales |
| DQ-12 | WARN | Nút danh mục chưa có tên (dùng tên tạm) | category |
| DQ-13 | ERROR | Một nút có nhiều cha | category |
| DQ-14 | ERROR (dừng ETL) | Chu trình / nút không về gốc | category |
| DQ-15 | WARN | Không xác định phương thức thanh toán → khóa 0 | order_item_sales |
| DQ-16 | ERROR | Σ voucher ≠ `discount_amount` dòng hàng | order_item_promotion, order_item_sales |
| DQ-17 | ERROR | Tồn âm hoặc giữ hàng > tồn | inventory_daily |
| DQ-18 | WARN | Tồn ngày d ≠ tồn d−1 + Σ biến động ngày d | inventory_daily (mức bảng) |
| DQ-19 | ERROR | Chi phí/lượt âm hoặc `impressions < clicks` | ad_spend_daily |
| DQ-20 | WARN | Chi phí ngoài thời gian chạy chiến dịch | ad_spend_daily |
| DQ-21 | WARN | Thiếu thương hiệu → giá trị mặc định | product |
| DQ-22 | WARN | Loại biến động kho ngoài Import/Sale/Return/Adjustment | inventory_daily |
| DQ-23 | ERROR | Thay đổi dimension **đến muộn** (xem §7.3) | Load: product, seller, customer |

**Nguyên tắc ERROR vs WARN:** ERROR = dữ liệu sai nặng đến mức nạp vào kho sẽ gây sai số liệu → cách ly và **loại**. WARN = dữ liệu dùng được nhưng đáng ghi nhận → **giữ**, đánh dấu `dq_status='WARN'`, vẫn lưu ở quarantine để theo dõi.

### 4.7. Chứng minh cơ chế cách ly bằng lỗi chèn có chủ đích

OLTP do mock sinh rất sạch nên ít lỗi tự nhiên. [inject_test_errors.py](../dw/etl/inject_test_errors.py) chèn **7 ca lỗi** (số lượng âm, `net_amount` lệch, kênh lạ `TIKTOK`, SKU không tồn tại, thiếu `completed_at`, khách trùng, email sai) **chỉ vào `raw` của một batch kiểm thử riêng** (batch 3, loại `TEST_ERRORS`). Kết quả: batch này cách ly 67 dòng so với 37 của batch 1 cùng dữ liệu nền. Báo cáo luôn ghi rõ đây là lỗi **chèn**, không phải lỗi phát sinh từ nguồn.

---

## 5. Xây dựng kho dữ liệu: mô hình và DDL

DDL theo thứ tự [dw/sql/run_ddl.sh](../dw/sql/run_ddl.sh): `00_init` → `05_profiling` → `20_stg` → `30_dw` → `40_mart` → `50_audit`.

### 5.1. Quy trình thiết kế (theo Kimball)

```mermaid
flowchart LR
  M1["M1 · Khảo sát nguồn<br/>chủ đề, quy tắc tích hợp IR-01..10<br/>quy tắc lưu vết NV/TV"] --> M2["M2 · Chốt grain<br/>3 fact atomic<br/>tháp phân tầng"]
  M2 --> M3["M3 · Thiết kế vật lý<br/>galaxy schema, bus matrix<br/>DDL + từ điển"] --> ETL["M4 · ETL"]
```

1. **Chọn quy trình nghiệp vụ:** Bán hàng, Tồn kho, Marketing.
2. **Chốt grain** *trước* khi chọn dimension/measure (M2).
3. **Chọn dimension** dùng chung (conformed) → bus matrix.
4. **Chọn measure** và phân loại additive / semi-additive / non-additive.

### 5.2. Ba bảng fact và grain

| Fact | Loại | Grain (một dòng là…) | Khóa nghiệp vụ / PK | Quyết định đáng chú ý |
|---|---|---|---|---|
| `fact_order_item` | Transaction | Một **dòng sản phẩm** của một đơn đã `Completed`, ghi nhận vào **ngày hoàn tất** | `(date_key, source_system, order_id, line_number)` | `date_key` = ngày hoàn tất (doanh thu được ghi nhận khi hoàn tất); ngày đặt là vai trò thứ hai của `dim_date`. Không đẩy tổng đơn xuống dòng (chia sẻ gây sai số) |
| `fact_inventory_snapshot` | Periodic snapshot | Tồn của một **sản phẩm tại một kho cuối một ngày** | `(date_key, product_key, warehouse_key)` | Snapshot **thưa** (86% cặp kho–SKU có dòng): *không có dòng* = không kinh doanh, **khác** tồn = 0 (`stockout_flag = 1`) |
| `fact_ad_spend` | Periodic (tháng) | Chi phí của một **chiến dịch trên một kênh trong một tháng** | `(month_key, campaign_key, channel_key)` | Nguồn có chi tiết ngày nhưng fact ở grain tháng có chủ đích (doanh thu được so với quảng cáo ở mức tháng–kênh); bản ngày giữ ở `stg.ad_spend_daily` |

### 5.3. Galaxy schema (3 fact dùng chung dimension)

```mermaid
erDiagram
  dim_date ||--o{ fact_order_item : "date_key (hoàn tất) / order_date_key (đặt)"
  dim_product ||--o{ fact_order_item : product_key
  dim_category ||--o{ fact_order_item : category_key
  dim_seller ||--o{ fact_order_item : seller_key
  dim_customer ||--o{ fact_order_item : customer_key
  dim_customer_profile ||--o{ fact_order_item : customer_profile_key
  dim_channel ||--o{ fact_order_item : channel_key
  dim_payment_method ||--o{ fact_order_item : payment_method_key
  dim_campaign ||--o{ fact_order_item : campaign_key
  dim_promotion_group ||--o{ fact_order_item : promotion_group_key
  dim_promotion_group ||--|{ bridge_promotion_group : ""
  dim_promotion ||--o{ bridge_promotion_group : ""
  dim_date ||--o{ fact_inventory_snapshot : date_key
  dim_product ||--o{ fact_inventory_snapshot : product_key
  dim_warehouse ||--o{ fact_inventory_snapshot : warehouse_key
  dim_category ||--o{ fact_inventory_snapshot : category_key
  dim_month ||--o{ fact_ad_spend : month_key
  dim_campaign ||--o{ fact_ad_spend : campaign_key
  dim_channel ||--o{ fact_ad_spend : channel_key
  dim_category ||--o{ bridge_category_hierarchy : "ancestor / descendant"
```

**Bus matrix** (✔ = fact dùng dimension đó):

| Dimension | fact_order_item | fact_inventory_snapshot | fact_ad_spend |
|---|:-:|:-:|:-:|
| Date (2 vai trò) / Month | ✔ | ✔ | ✔ (Month) |
| Product (SCD2) | ✔ | ✔ | — |
| Category (cây + closure) | ✔ | ✔ | — |
| Seller (SCD2 + SCD3) | ✔ | — | — |
| Customer (SCD2) + Customer_Profile (mini-dim) | ✔ | — | — |
| Channel | ✔ | — | ✔ |
| Payment_Method, Promotion (bridge) | ✔ | — | — |
| Campaign | ✔ | — | ✔ |
| Warehouse | — | ✔ | — |

Các fact **không nối trực tiếp với nhau**; so sánh giữa các fact (drill-across) làm qua dimension dùng chung sau khi tổng hợp từng phía (§9).

### 5.4. Các nguyên tắc thiết kế vật lý

| Nguyên tắc | Thể hiện trong DDL | Lý do |
|---|---|---|
| **Khóa thay thế (surrogate key)** | `serial` ở `dim_product/seller/customer`; khóa danh mục = mã Tiki; khóa nhỏ = chính ID nguồn | Fact trỏ **đúng phiên bản** SCD2; tách khỏi khóa nghiệp vụ của nguồn |
| **Thành viên đặc biệt `-1` / `0`** | Mọi dimension có sẵn 2 dòng: `-1` = *Không áp dụng* (khách vãng lai, không chiến dịch, không voucher), `0` = *Chưa xác định* | Fact không bao giờ có FK NULL; phân biệt "không có" với "chưa biết". `0` được đếm và hiển thị trên dashboard |
| **Khoảng hiệu lực nửa mở** | `valid_from` (gồm) / `valid_to` (không gồm), `valid_to` mặc định `9999-12-31`, `CHECK (valid_from < valid_to)` | Một điều kiện tra khóa duy nhất, không xử lý NULL; hai phiên bản liền nhau không chồng không hở |
| **Một current/khóa do DB bảo đảm** | `CREATE UNIQUE INDEX … (seller_id) WHERE is_current`; `UNIQUE (seller_id, valid_from)` | Sai là DB từ chối, không chỉ ETL tự kiểm |
| **Tiền `numeric(18,2)`** | Mọi cột tiền | Kiểm tra `quantity × unit_price − round(discount) = round(net)` → 0 dòng lệch |
| **CHECK nhúng công thức** | `gross_amount = quantity × unit_price`; `net_revenue = gross_amount − discount_amount`; `0 ≤ commission_rate ≤ 1`; `quantity_available = on_hand − reserved`; `impressions ≥ clicks` | Công thức đúng được bảo vệ ngay trong database |
| **Partition tháng** | `fact_order_item`, `fact_inventory_snapshot` `PARTITION BY RANGE (date_key)`: 36 partition (2025-01 → 2027-12) + `default` | Tồn kho ~6,7 triệu dòng/năm; truy vấn theo tháng chỉ quét 1 partition |
| **PK fact = khóa nghiệp vụ + khóa partition** | `PRIMARY KEY (date_key, source_system, order_id, line_number)` | PostgreSQL yêu cầu khóa partition nằm trong PK; `completed_at` không đổi nên khóa vẫn duy nhất theo nghiệp vụ; **ETL upsert theo chính PK này** |
| **Index FK** | `ix_foi_product/seller/customer/order`, `ix_fis_product` | Phục vụ join / drill |
| **Từ điển dữ liệu từ một nguồn** | `COMMENT ON` mô tả + `audit.column_lineage` + view `audit.data_dictionary` | Phủ **200/200 cột** schema `dw`; xuất ra [M3_TU_DIEN_DU_LIEU.md](M3_TU_DIEN_DU_LIEU.md) |

### 5.5. Danh sách dimension và chiến lược lịch sử

| Dimension | Lịch sử | Ghi chú |
|---|---|---|
| `dim_date`, `dim_month` | SCD0 | Sinh tĩnh 2025-01-01 → 2027-12-31; cờ `is_weekend`, `is_holiday`, `is_double_day` (1/1 … 12/12), `is_month_end` |
| `dim_product` | **SCD2** (`list_price`, `category_key`, `is_active`, `unit_cost_est`) + SCD1 (tên, thương hiệu, `original_price`, `discount_rate`, `sku`, `seller_id`) | |
| `dim_seller` | **SCD2** (`tier`, `province_*`, `region`, `status`) + SCD1 (`shop_name`, `seller_name`, `email_domain`, `phone_masked`) | |
| `dim_seller_tier_t3` | **SCD3** | Bảng riêng: `current_tier`, `previous_tier`, `tier_changed_on` |
| `dim_customer` | **SCD2** (`province_*`, `region`) + SCD1 (nhận diện, giới tính, năm sinh…) | |
| `dim_customer_profile` | **Mini-dimension** | 125 tổ hợp + `-1`, `0` |
| `dim_category` + `bridge_category_hierarchy` | SCD1 + closure table | |
| `dim_promotion_group` + `bridge_promotion_group` | — | Bridge có `weighting_factor` |
| `dim_channel`, `dim_payment_method`, `dim_warehouse`, `dim_campaign`, `dim_promotion` | SCD1 | Danh mục nhỏ, ít đổi |

Nguyên tắc chọn: thuộc tính **làm thay đổi cách diễn giải số liệu quá khứ** (hạng, vùng, giá, danh mục, trạng thái) → giữ lịch sử (SCD2); thuộc tính chỉ để nhận diện/hiển thị (tên, liên hệ) → ghi đè (SCD1) để báo cáo không hiện hai tên cho cùng một đối tượng.

---

## 6. Giai đoạn Load (B3–B4)

Mã: [load.py](../dw/etl/load.py). Đầu vào `stg.*` của batch `TRANSFORMED`; đầu ra `dw.*`.

### 6.1. Thứ tự nạp và vì sao

```mermaid
flowchart TD
  C["1. dim_category + bridge_category_hierarchy<br/>(phải có trước vì dim_product tham chiếu category_key)"] --> S
  S["2. Dimension nhỏ SCD1<br/>channel, payment_method, warehouse, promotion<br/>campaign (sau channel vì tham chiếu target_channel_key)"] --> D
  D["3. Dimension SCD2: product, seller, customer<br/>+ SCD3: dim_seller_tier_t3"] --> F1
  F1["4. fact_order_item<br/>(nhóm voucher + bridge trước)"] --> F2["5. fact_inventory_snapshot"] --> F3["6. fact_ad_spend"]
  F3 --> RC["7. Đối soát RC-01..07, SCD-01/02"]
```

**Dimension trước, fact sau** vì fact cần tra khóa thay thế của dimension; **category trước product**, **channel trước campaign** vì có khóa ngoại. Tất cả trong **một transaction** (`run_load` trên một cursor).

### 6.2. Dimension nhỏ (SCD1)

`load_small` dùng `INSERT … ON CONFLICT (khóa) DO UPDATE … WHERE (cột cũ) IS DISTINCT FROM (cột mới)`: chỉ ghi khi thực sự có thay đổi, nên chạy lại không sinh ghi thừa và `rowcount` phản ánh đúng số dòng đổi.

### 6.3. Tra khóa dimension theo thời điểm giao dịch

Đây là bước làm cho SCD2 có ý nghĩa. Khi nạp `fact_order_item`:

```sql
LEFT JOIN dw.dim_seller ds ON ds.seller_id = s.seller_id
      AND s.completed_at::date >= ds.valid_from AND s.completed_at::date < ds.valid_to
```

Tương tự cho `dim_product` và `dim_customer` (theo `completed_at`); `fact_inventory_snapshot` tra `dim_product` theo `balance_date`. Kết quả: **đơn cũ trỏ phiên bản cũ, đơn mới trỏ phiên bản mới**, và fact đã nạp không cần sửa khi dimension đổi.

Quy ước khi không tra được:

| Trường hợp | Khóa gán |
|---|---|
| `customer_id` NULL (khách vãng lai) | `customer_key = -1` |
| Có `customer_id` nhưng không tra được phiên bản | `0` |
| Không có chiến dịch (`campaign_id` NULL) | `campaign_key = -1` |
| Không có voucher | `promotion_group_key = -1` |
| Không xác định được phương thức thanh toán (payment đến muộn) | `payment_method_key = 0` (cảnh báo DQ-15) |
| Sản phẩm / seller / kênh không tra được | `0` |

### 6.4. `fact_order_item`

1. Tạo/tái dùng **nhóm voucher** và bridge (§7.5).
2. Dựng bảng tạm `tmp_fact_order_item` với toàn bộ khóa dimension và measure.
3. **Upsert** theo PK nghiệp vụ `(date_key, source_system, order_id, line_number)`:
   - Chạy lại không nhân đôi dòng (idempotent, kiểm thử T3).
   - Dòng đổi trạng thái sau đó (ví dụ `Fulfilled → Returned`) được **cập nhật ở batch sau**; `updated_batch_id` ghi batch cập nhật.
   - Hàm `upsert` đếm số khóa đã tồn tại *trước* khi chèn để tách "mới" khỏi "cập nhật" (bảng partition không cho `RETURNING xmax`).
4. Gán `customer_profile_key` bằng `PROFILE_SQL` (§7.4).
5. Measure dẫn xuất: `commission_amount = round(net × commission_rate, 2)`, `seller_net_amount = net − commission`, `cost_amount_est = quantity × unit_cost_est`, `gross_margin_est = net − cost_amount_est`.

### 6.5. `fact_inventory_snapshot`

Ghép `inventory_daily_balance` (tồn cuối ngày) với tổng biến động theo loại trong ngày (`qty_imported`, `qty_sold`, `qty_returned`, `qty_adjusted`). `inventory_value_est = quantity_on_hand × unit_cost_est` của **đúng phiên bản sản phẩm** tại `balance_date`. Upsert theo `(date_key, product_key, warehouse_key)`.

### 6.6. `fact_ad_spend` — tính lại theo tháng

Fact ở grain tháng nhưng dữ liệu về theo ngày, và tháng đang chạy chưa kết thúc. Vì vậy `load_ad_spend`:

1. Hợp nhất `stg.ad_spend_daily` của batch hiện tại **và** của mọi batch `SUCCESS` trước (`DISTINCT ON (ad_spend_log_id)` giữ bản mới nhất).
2. Xác định các `month_key` batch này chạm tới.
3. **Xóa và dựng lại trọn** các tháng đó từ mọi dòng ngày hợp lệ (`sum(cost_amount)`, `sum(impressions)`, `sum(clicks)`, `count(DISTINCT log_date) AS active_days`).

Tính lại trọn tháng (thay vì cộng dồn) giúp kết quả luôn đúng dù batch đến lặp hay bị chạy lại.

---

## 7. Các kỹ thuật nâng cao

### 7.1. Tổng quan

| Kỹ thuật | Áp dụng | Giải quyết |
|---|---|---|
| **SCD0** | `dim_date`, `dim_month` | Thuộc tính lịch bất biến |
| **SCD1** | Tên/liên hệ; các dimension nhỏ | Giá trị đúng nhất hiện tại, sửa sai lan toàn lịch sử |
| **SCD2** (snapshot-diff + hash) | `dim_product`, `dim_seller`, `dim_customer` | "Thuộc tính lúc giao dịch là gì?" |
| **SCD3** | `dim_seller_tier_t3` | "Hạng hiện tại và liền trước là gì?" |
| **Mini-dimension** (tinh thần SCD4) | `dim_customer_profile` | Thuộc tính đổi rất nhanh không làm phình bảng khách |
| **Bridge table (nhiều–nhiều có trọng số)** | `dim_promotion_group` + `bridge_promotion_group` | Nhiều voucher/dòng hàng mà không tính trùng |
| **Bridge table (phân cấp) / closure table** | `bridge_category_hierarchy` | Cộng theo cây danh mục không đều cấp |
| **Role-playing dimension** | `dim_date` ↔ `date_key` (hoàn tất) / `order_date_key` (đặt) | Một bảng ngày, nhiều vai trò |
| **Degenerate dimension** | `order_code` trong fact | Mã đơn không cần bảng dimension riêng |
| **Conformed dimension + drill-across** | Date/Month, Product, Category, Channel, Campaign | So sánh giữa các fact |
| **Semi-additive / non-additive measure** | Tồn kho; AOV, tỷ lệ | Không cộng sai qua chiều thời gian |
| **Late-arriving data** | Dimension (DQ-23), payment, đơn hoàn tất cuối ngày | Dữ liệu đến sau thời điểm nó có hiệu lực |
| **Incremental load + watermark; idempotent upsert** | Extract/Load | Nạp tăng dần, chạy lại an toàn |
| **Partition + MV + index** | Fact lớn, mart | Hiệu năng (đo ở BM01–BM03) |

### 7.2. SCD2 bằng snapshot-diff + hash

**Tại sao phải "tự tạo" lịch sử:** OLTP không lưu lịch sử. Kho tạo lịch sử bằng cách **so sánh snapshot mỗi batch** với phiên bản `is_current` trong `dw` (quy tắc TV-02). Cách này phù hợp vì dimension nhỏ (≈ 481 seller, 3.532 sản phẩm, ≈ 10.500 khách) nên trích FULL mỗi batch là rẻ.

**Phát hiện thay đổi bằng hai hash** (tính ở Transform):

| | `scd1_hash` = md5 của… | `scd2_hash` = md5 của… |
|---|---|---|
| Seller | `shop_name`, `seller_name`, `email`, `phone` | `tier`, `province_code`, `status` |
| Khách | `full_name`, `phone_number`, `email` | `province_code` |
| Sản phẩm | tên, thương hiệu, `original_price`, `discount_rate` | `price`, `category_id`, `is_active` |

Một phép so sánh thay vì so từng cột, và **tách được** thay đổi SCD1 khỏi SCD2.

**Thuật toán `load_scd`** (dùng chung cho 3 dimension, cấu hình ở `SCD_DIMS`):

```mermaid
flowchart TD
  S["Dòng stg (có effective_date = ngày updated_at)"] --> N{"Khóa nghiệp vụ<br/>đã có trong dim?"}
  N -- Chưa --> I["Phiên bản đầu<br/>valid_from = 1900-01-01"]
  N -- Có --> H1{"scd1_hash khác?"}
  H1 -- Có --> U["UPDATE cột SCD1<br/>trên MỌI phiên bản của khóa"]
  H1 -- Không --> H2
  U --> H2{"scd2_hash khác<br/>phiên bản current?"}
  H2 -- Không --> X["Không làm gì"]
  H2 -- Có --> D{"effective_date so với<br/>valid_from của current"}
  D -- "nhỏ hơn" --> Q["ĐẾN MUỘN → quarantine DQ-23<br/>không sửa hồi tố"]
  D -- "bằng" --> E["Cùng ngày → sửa tại chỗ<br/>phiên bản current"]
  D -- "lớn hơn" --> O["Đóng current: valid_to = effective_date<br/>Mở bản mới: valid_from = effective_date"]
```

Các câu SQL cốt lõi (rút từ [load.py](../dw/etl/load.py)):

```sql
-- 1) Khóa mới → phiên bản đầu
INSERT INTO dw.dim_seller (...,valid_from) SELECT ..., DATE '1900-01-01' FROM tmp_src s
WHERE NOT EXISTS (SELECT 1 FROM dw.dim_seller d WHERE d.seller_id = s.seller_id);

-- 2) SCD1: ghi đè MỌI phiên bản
UPDATE dw.dim_seller d SET shop_name = s.shop_name, ..., scd1_hash = s.scd1_hash
FROM tmp_src s WHERE d.seller_id = s.seller_id AND d.scd1_hash <> s.scd1_hash;

-- 3) SCD2: phân loại thay đổi so với phiên bản current
CREATE TEMP TABLE tmp_chg AS
SELECT s.*, d.seller_key AS cur_key, d.valid_from AS cur_from FROM tmp_src s
JOIN dw.dim_seller d ON d.seller_id = s.seller_id AND d.is_current WHERE d.scd2_hash <> s.scd2_hash;
--    đến muộn  → INSERT audit.quarantine ... WHERE effective_date <  cur_from   (DQ-23)
--    cùng ngày → UPDATE tại chỗ              WHERE effective_date =  cur_from
--    sau       → UPDATE valid_to, is_current = false  rồi  INSERT bản mới valid_from = effective_date
```

**Lý do từng quy tắc:**

| Quy tắc | Lý do |
|---|---|
| Phiên bản đầu `valid_from = 1900-01-01` | Mọi giao dịch đều tra được khóa, kể cả cũ hơn ngày kho bắt đầu theo dõi |
| `valid_to = 9999-12-31` cho bản hiện hành | Một điều kiện tra khóa, không cần xử lý NULL |
| Khoảng `[valid_from, valid_to)` | Ngày đổi thuộc về phiên bản mới; không chồng, không hở |
| Cùng ngày → sửa tại chỗ | Mức chi tiết của hiệu lực là ngày: một ngày chỉ có một phiên bản |
| Đến muộn → cách ly | Sửa hồi tố buộc gán lại khóa cho fact đã nạp; ưu tiên **giữ ổn định số liệu đã báo cáo** và để lại dấu vết kiểm tra |
| SCD1 ghi đè mọi phiên bản | Sửa lỗi nhập liệu có hiệu lực trên toàn lịch sử |
| Số phiên bản đóng phải = số phiên bản mở | Sai thì `RuntimeError` ngay trong `load_scd` |

**Ngày hiệu lực** (`effective_date`) = ngày của `updated_at` nguồn (nếu rỗng dùng `created_at`/`registration_date`) — quy tắc TV-03.

**Ví dụ thật (batch 6–7):** seller **9455** đổi `Normal → Mall` ngày 25/01. Kho có 2 phiên bản; 13 dòng bán (03–24/01, 3,1 triệu đ) trỏ phiên bản `Normal`, 3 dòng (từ 29/01) trỏ `Mall`. `mart.mv_sales_month_seller_tier` phân biệt `tier_at_sale` (lúc bán) với `tier_current` (hiện tại).

### 7.3. Dữ liệu đến muộn (late-arriving)

| Loại | Cách xử lý |
|---|---|
| **Thay đổi dimension đến muộn** (`effective_date` < `valid_from` hiện hành) | Cách ly **DQ-23**, không sửa hồi tố. Đổi lại số liệu đã báo cáo ổn định; cần xử lý thủ công nếu muốn đưa vào lịch sử |
| **Payment đến muộn** (đơn hoàn tất cuối ngày, giao dịch ghi sang ngày sau) | Extract kéo thêm đơn có payment trong cửa sổ (§3.2); fact tạm nhận `payment_method_key = 0` (cảnh báo DQ-15), **cập nhật ở batch sau** nhờ upsert |
| **Đơn hoàn tất trong ngày chưa chốt** | Loại khỏi batch (`completed_at < T`), nhận ở batch sau |
| **Dòng đổi trạng thái sau** (trả hàng) | Upsert cập nhật `is_returned`, `updated_batch_id` |

### 7.4. SCD3 và mini-dimension

**SCD3 — `dim_seller_tier_t3`** (`load_seller_t3`): mỗi seller một dòng.

```sql
-- seller mới: current_tier = tier, previous_tier = NULL
-- hạng đổi:
UPDATE dw.dim_seller_tier_t3 t SET previous_tier = t.current_tier, current_tier = s.tier,
       tier_changed_on = s.effective_date
FROM stg.seller s WHERE s.seller_id = t.seller_id AND s.tier <> t.current_tier;
```

SCD3 đặt ở **bảng riêng** để không làm rối `dim_seller`; lịch sử đầy đủ vẫn ở SCD2. Dùng cho câu hỏi nhanh "vừa đổi từ đâu sang đâu". (Kế hoạch ban đầu dùng SCD3 cho giá, nhưng engine mock không có hành động đổi giá nên chuyển sang hạng seller để có dữ liệu thật.)

**Mini-dimension — `dim_customer_profile`:** hạng khách đổi ~25 lượt/ngày, chi tiêu và tần suất đổi sau từng đơn. Nếu đưa vào `dim_customer` dạng SCD2, bảng sẽ phình rất nhanh (tối đa ~8.500 lượt đổi hạng/năm so với ~10.500 khách). Giải pháp: tách phần "hay đổi" sang bảng nhỏ **sinh sẵn mọi tổ hợp** (5 hạng × 5 nhóm chi tiêu 12 tháng × 5 nhóm tần suất = **125**, + `-1`, `0`) → khóa ổn định, không phụ thuộc thứ tự nạp.

| Thuộc tính | Giá trị | Cách tính |
|---|---|---|
| `membership_tier` | Member, Silver, Gold, Platinum, Không rõ | `stg.customer` của batch |
| `spend_band_12m` | Chưa mua, < 1 triệu, 1–5 triệu, 5–20 triệu, > 20 triệu | Σ `net_revenue` 365 ngày **trước** ngày giao dịch |
| `frequency_band` | 0 đơn, 1 đơn, 2–3 đơn, 4–9 đơn, ≥ 10 đơn | Số đơn phân biệt 365 ngày trước |

`PROFILE_SQL` chạy ngay sau upsert fact: với mỗi dòng của batch, lấy lịch sử của khách (theo `customer_id`, gồm **mọi phiên bản SCD2**) với `h.date_key < l.date_key` — điều kiện *nhỏ hơn* bảo đảm đơn hiện tại không tự tính vào hồ sơ của chính nó, nên đơn đầu tiên luôn thuộc "Chưa mua / 0 đơn". Rồi chia nhóm bằng `CASE` và tra `dim_customer_profile`. Fact trỏ thẳng đến mini-dimension, không đi qua `dim_customer`.

### 7.5. Bridge table cho khuyến mãi (nhiều–nhiều có trọng số)

**Vấn đề:** dòng hàng ↔ voucher là nhiều–nhiều. Nếu nối thẳng, dòng dùng 2 voucher bị nhân thành 2 dòng và doanh thu tính 2 lần.

**Giải pháp:** giữ fact đúng grain "1 dòng hàng", chỉ thêm **một** khóa `promotion_group_key`.

```mermaid
erDiagram
  fact_order_item }o--|| dim_promotion_group : promotion_group_key
  dim_promotion_group ||--o{ bridge_promotion_group : promotion_group_key
  dim_promotion ||--o{ bridge_promotion_group : promotion_key
```

| Bảng | Nội dung |
|---|---|
| `dim_promotion_group` | Một **tổ hợp voucher**; `group_signature` UNIQUE, dạng `'promo_id:weight,…'` sắp theo `promotion_id` |
| `bridge_promotion_group` | `(promotion_group_key, promotion_key, weighting_factor)`, `CHECK (0 < weight ≤ 1)` |
| Thành viên đặc biệt | Nhóm `-1` (`NONE` — không voucher), `0` (`UNKNOWN`), không có dòng bridge |

**Cách tính:**

- Transform: `weighting_factor = round(applied_discount_amount / Σ applied_discount_amount của dòng, 6)`; `group_signature` ghép từ các cặp `promotion_id:weight`.
- Load: chỉ thêm chữ ký **chưa có** vào `dim_promotion_group` (nhóm tái dùng giữa batch và giữa dòng hàng); bridge dùng `ON CONFLICT DO NOTHING` nên chạy lại không nhân đôi.
- Ví dụ: dòng giảm 30.000 đ gồm voucher A 20.000 đ và B 10.000 đ → weight 0,666667 và 0,333333, chữ ký `A:0.666667,B:0.333333`; fact vẫn 1 dòng với `discount_amount = 30.000`.

**Cách truy vấn đúng:**

```sql
SELECT p.promo_code, sum(f.discount_amount * b.weighting_factor) AS giam_gia_phan_bo
FROM dw.fact_order_item f
JOIN dw.bridge_promotion_group b USING (promotion_group_key)
JOIN dw.dim_promotion p USING (promotion_key)
GROUP BY 1;
```

Quên nhân `weighting_factor` thì dòng 2 voucher bị tính 60.000 đ thay vì 30.000 đ. Quyết định thiết kế D4: bridge **chỉ giữ `weighting_factor`**, không giữ số tiền phân bổ, vì số tiền thuộc dòng hàng chứ không thuộc nhóm voucher dùng chung.

**Kiểm tra:** RC-03a (Σ weight mỗi nhóm = 1), RC-03b (Σ `applied_discount` nguồn = Σ `discount_amount × weight`), DQ-16 ở Transform.

> **Giới hạn trung thực:** engine mock chỉ áp 1 voucher hàng hóa mỗi đơn nên weight thực tế luôn bằng 1; ca 2 voucher chưa kiểm chứng bằng dữ liệu hay ca kiểm soát.

### 7.6. Bridge phân cấp — closure table cho cây danh mục

**Vấn đề:** cây danh mục không cân bằng (nhánh sâu, nhánh nông) nên không dùng được cột cố định `level_1, level_2…`; muốn cộng doanh thu ở **bất kỳ nút nào** kể cả cây con.

**Cấu trúc:** `dim_category` (mỗi nút một dòng, khóa cha tự tham chiếu) + `bridge_category_hierarchy(ancestor_key, descendant_key, depth)` — mỗi cặp tổ tiên–hậu duệ một dòng, **kể cả cặp tự thân `depth = 0`**. Ví dụ nút lá "Phấn phủ" có 4 dòng: chính nó (0), cha (1), ông (2), gốc (3).

**Xây dựng** (`load_category`): upsert `dim_category` theo SCD1 (chỉ ghi khi đổi) → gán `parent_category_key`, `root_category_key` **sau khi** mọi nút đã có (do khóa ngoại tự tham chiếu) → xóa và **dựng lại toàn bộ closure** bằng CTE đệ quy trong cùng transaction. Tính đường đi một lần khi nạp; mọi truy vấn cây con sau đó là `JOIN` thường, người viết báo cáo không cần CTE đệ quy.

```sql
-- Lọc một nút bất kỳ, gồm toàn bộ cây con
SELECT sum(f.net_revenue) FROM dw.fact_order_item f
WHERE f.category_key IN (SELECT descendant_key FROM dw.bridge_category_hierarchy
                         WHERE ancestor_key = :category_key);
```

**Lưu ý tránh cộng lặp:** closure có một dòng cho mỗi tổ tiên, nên khi cộng phải chọn **một cấp** (ví dụ chỉ gốc). Kiểm chứng: Σ doanh thu qua 5 danh mục gốc = Σ trực tiếp trên fact (858.670.245 đ ở batch 4) — không tính trùng.

### 7.7. Measure theo loại cộng và drill-across

| Loại | Ví dụ | Quy tắc |
|---|---|---|
| **Additive** | `net_revenue`, `quantity`, `cost_amount` | Cộng qua mọi chiều |
| **Semi-additive** | `quantity_on_hand`, `inventory_value_est` | **Không cộng qua thời gian** (tồn cuối kỳ ≠ Σ các ngày); dùng tồn cuối kỳ (`end_on_hand`) hoặc bình quân (`avg_on_hand`). Kiểm chứng: tồn cuối kỳ 5.669.223 ≠ SUM qua ngày 175.754.845 |
| **Non-additive** | AOV, `return_rate`, `ctr`, `cpc` | **Không bao giờ cộng**; tính lại từ tử và mẫu đã tổng hợp ở từng kỳ |
| **Đếm phân biệt** | Số đơn, số khách | Một đơn có nhiều dòng nên **không cộng** qua grain; MV đặt hậu tố `_na`, KPI theo kỳ tính trực tiếp từ fact atomic |

**Drill-across** (so sánh giữa các fact qua dimension dùng chung): `FULL OUTER JOIN` trên `month_key`/`channel_key` giữ cả nhóm chỉ có một phía — hiện kênh **App có doanh thu nhưng chưa có chi phí quảng cáo**, một `INNER JOIN` sẽ làm mất doanh thu đó. Join tồn kho–bán hàng theo **`product_id`** (mã nghiệp vụ), không theo `product_key`, vì một sản phẩm có thể có nhiều khóa thay thế qua các phiên bản SCD2.

### 7.8. Idempotency, incremental load, hiệu năng

- **Idempotent:** fact upsert theo PK nghiệp vụ; SCD so hash nên không sinh phiên bản mới nếu không đổi; bridge `ON CONFLICT DO NOTHING`; `load --reload` nạp lại batch SUCCESS mới nhất → không thêm dòng/phiên bản nào (T3: fact 3.419 dòng, Σ net 2.590.938.257, md5 trùng trước/sau cả hai lần).
- **Incremental:** watermark + cửa sổ ngày (§2.1, §3.2); dimension FULL snapshot để so sánh.
- **Hiệu năng (đo ở BM01–BM03, 390 lượt, 100% kết quả trùng hash):** MV giảm truy vấn tháng×danh mục từ 6.170 ms xuống 2,5 ms (×2.481); partition tháng ×2,96 cho truy vấn 1 tháng khi không có index nhưng **chậm hơn** (×0,84) khi quét cả năm; index `(seller_key, date_key)` ×189 khi lọc 1 seller + 1 tháng. Các ca không lợi được ghi trung thực.

---

## 8. Đối soát, giao dịch và xử lý lỗi (B5)

### 8.1. Một transaction cho B3 + B4 + B5

Dimension, fact và đối soát chạy trong **một transaction**. Bất kỳ kiểm tra nào không đạt → `RuntimeError` → **rollback toàn bộ** (kho không có dòng dở dang), kết quả đối soát vẫn được ghi (transaction riêng) để xem nguyên nhân, `batch_log` → `FAILED`. Với `--reload` thất bại thì batch `SUCCESS` cũ giữ nguyên.

### 8.2. Danh mục đối soát

| Mã | Kiểm tra | Điều kiện đạt |
|---|---|---|
| RC-01 | Σ `net_amount` dòng hợp lệ (stg) = Σ `net_revenue` fact | Bằng tuyệt đối |
| RC-02 | Số dòng hợp lệ = số dòng fact mới/cập nhật | Bằng |
| RC-03a | Số nhóm voucher có Σ `weighting_factor` ≠ 1 | 0 |
| RC-03b | Σ giảm giá nguồn = Σ `discount × weight` qua bridge | Sai số ≤ 0,01 |
| RC-04 | Tồn kho fact khớp từng (sku, kho, ngày) của stg | Bằng |
| RC-05 | Σ chi phí QC (stg ngày, các tháng của batch) = Σ `fact_ad_spend` | Bằng |
| RC-06 | Số dòng fact có FK mồ côi | 0 |
| RC-06i | Số dòng dùng khóa `0` | **Chỉ thông tin**, không chặn |
| RC-07 | Đọc = hợp lệ + cảnh báo + cách ly + trùng (mọi thực thể) | Bằng (ghi ở Transform) |
| SCD-01 | Số cặp phiên bản chồng lấn khoảng hiệu lực | 0 |
| SCD-02 | Số khóa nghiệp vụ không có đúng 1 phiên bản current | 0 |

Mỗi batch SUCCESS có **15 kiểm tra đạt** (SCD-01/02 chạy cho cả 3 dimension).

### 8.3. Phân tầng phòng thủ

| Tầng | Bắt lỗi gì | Bằng cơ chế |
|---|---|---|
| Database | Hai bản current, khoảng hiệu lực sai, tiền âm, công thức sai, FK mồ côi | `UNIQUE … WHERE is_current`, `CHECK`, `FOREIGN KEY` |
| Transform | Dòng nguồn sai/bẩn | DQ ERROR → quarantine; ngưỡng 5% |
| Load | Thay đổi dimension đến muộn; số phiên bản đóng ≠ mở | DQ-23; `RuntimeError` |
| Đối soát | Số liệu nguồn ≠ đích | RC-01..06, SCD-01/02 |
| Bất biến `raw` | Sửa nhầm dữ liệu gốc | Trigger chặn UPDATE/DELETE/TRUNCATE |

### 8.4. Truy vết (audit)

| Bảng | Nội dung |
|---|---|
| `audit.batch_log` | Mỗi batch: loại, trạng thái, watermark, thời gian, thông báo (có thời gian từng bước) |
| `audit.batch_table_log` | Theo từng (batch, giai đoạn, bảng): số đọc / hợp lệ / cảnh báo / cách ly / trùng / ghi, checksum |
| `audit.dq_result` | Theo (batch, quy tắc, bảng): số dòng kiểm, số dòng vi phạm |
| `audit.quarantine` | Dòng bị cách ly: `rule_code`, `severity`, `reason`, `payload jsonb`, `resolved_batch_id` |
| `audit.reconciliation` | Kết quả RC-xx, giá trị nguồn/đích, `passed` |
| `audit.column_lineage` | Nguồn gốc từng cột của `dw` |

---

## 9. Tầng Mart (B6)

DDL: [401_mart.sql](../dw/sql/40_mart/401_mart.sql). Refresh **sau khi batch SUCCESS** bằng `mart.refresh_all(batch_id)`.

### 9.1. Tháp phân tầng

```mermaid
flowchart BT
  L0["Tầng 0 · raw / stg / audit"] --> L1
  L1["Tầng 1 · Atomic (dw): 3 fact + dimension SCD"] --> L2
  L2["Tầng 2 · Ngày<br/>mv_sales_day_product"] --> L3
  L3["Tầng 3 · Tháng<br/>mv_sales_month_category / channel / seller_tier / customer_region<br/>mv_inventory_month_product · mv_ads_month_channel · mv_promotion_month"] --> L4
  L4["Tầng 4 · KPI năm/quý/tháng<br/>v_kpi_period (từ fact atomic, GROUPING SETS)"]
```

Quy tắc: MV chỉ lưu measure **cộng được** + số đếm phân biệt đúng *tại grain của MV*; tỷ lệ và bình quân (non-additive) tính trong view từ tử và mẫu đã tổng hợp.

### 9.2. Tám materialized view

| MV | Grain | Mục đích |
|---|---|---|
| `mv_sales_day_product` | ngày × sản phẩm × seller × kênh | Tầng 2 |
| `mv_sales_month_category` | tháng × danh mục lá × kênh | Doanh thu theo cây |
| `mv_sales_month_channel` | tháng × kênh | Phía bán hàng của drill-across |
| `mv_sales_month_seller_tier` | tháng × seller | **SCD2 vs hiện tại**: `tier_at_sale` / `tier_current` |
| `mv_sales_month_customer_region` | tháng × tỉnh lúc mua × tỉnh hiện tại | SCD2 khách |
| `mv_inventory_month_product` | tháng × sản phẩm × kho | Semi-additive: `end_on_hand` (hàng cuối kỳ qua `row_number() … rn = 1`), `avg_on_hand`, `stockout_days` |
| `mv_ads_month_channel` | tháng × kênh | Phía quảng cáo của drill-across |
| `mv_promotion_month` | tháng × voucher | Giảm giá phân bổ **có nhân weight** |

Mỗi MV có **unique index** để dùng `REFRESH MATERIALIZED VIEW CONCURRENTLY` — dashboard vẫn đọc được trong lúc refresh. Lỗi refresh **không hủy** batch: mart giữ bản cũ và `mart.v_data_freshness.mart_stale = true` để dashboard hiển thị "dữ liệu cũ".

### 9.3. Khác

- **24 KPI** định nghĩa một chỗ (`mart.kpi_definitions`: công thức, nguồn, A/SA/NA, lỗi thường gặp).
- **`mart.v_consistency_check`:** một view, 21 kiểm tra (FK mồ côi, grain, hiệu lực SCD2, fact trỏ đúng phiên bản, tổng tiền khớp giữa fact và MV, đẳng thức tiền, bridge, đối soát ETL), chạy ~1,3 giây — bản rút gọn của bộ kiểm thử, dùng khi demo.
- **Dashboard Streamlit + Plotly** (role `dw_analyst`): chế độ Thống kê (nghiệp vụ) và chế độ Kỹ thuật (SCD, drill-across, chất lượng dữ liệu, hiệu năng).

---

## 10. Kiểm chứng và số liệu

Bộ kiểm thử [run_tests.py](../dw/tests/run_tests.py) (`bash dw/tests/run_tests.sh`, ~2,5 phút) — mỗi kiểm thử **tự tính lại kết quả bằng truy vấn độc lập với mã ETL** rồi so với kho/mart. Kết quả: **58/58 PASS**.

| Tiêu chí | Nội dung | Kết quả | Số liệu tiêu biểu |
|---|---|---|---|
| T1 Mô hình | PK/FK đầy đủ; grain = khóa nghiệp vụ; từ điển phủ 100%; bridge Σ weight = 1 | 14/14 | 3.419 dòng fact = 3.419 dòng bán; từ điển 200/200 cột |
| T2 Dữ liệu | RC-01..07 mọi batch; cách ly có lý do; 0 FK mồ côi; lỗi chèn bị bắt | 10/10 | 4 batch × 15 đối soát đạt; 224 dòng cách ly, 0 thiếu lý do |
| T3 Cập nhật | `--reload` hai lần không đổi dữ liệu; lỗi giữa batch → rollback | 5/5 | md5 trùng trước/sau |
| T4 Lịch sử | Không chồng lấn/hở; fact gắn đúng phiên bản; SCD3 khớp SCD2 | 10/10 | Seller 9455: 13 dòng hạng Normal, 3 dòng hạng Mall |
| T5 Báo cáo | Mart = truy vấn độc lập; drill-across giữ nhóm một phía; cây không cộng lặp | 9/9 | AOV từ tổng = atomic = 864.799 |
| T6 Hiệu năng | BM01–03 tương đương hash | 5/5 | 390 lượt đo |
| T7 Tái lập | README đủ seed/cấu hình/lệnh; checksum Extract trùng | 5/5 | 19/19 bảng trùng |

**Điều bộ kiểm thử đã phát hiện:** một kiểm tra mart cũ (đạt 21/21 ở batch 4) báo lệch 11.688 đơn vị tồn kho ngay khi dữ liệu có phiên bản SCD2 thật, vì công thức độc lập gom theo `product_key` thay vì `product_id`. Đây là lỗi của **bài kiểm thử**, mart đúng; đã sửa.

Ca kiểm thử SCD có kiểm soát ([test_scd_load.py](../dw/tests/test_scd_load.py), 10/10): tạo batch giả trong một transaction rồi **rollback**, kho không đổi. Phủ SCD2 khách/seller/sản phẩm, SCD1, SCD3, tra theo thời điểm (15/01 → giá 135.000 đ, 05/02 → 148.500 đ, hai khóa khác nhau), đổi 2 lần cùng ngày, và đến muộn → DQ-23.

---

## 11. Giới hạn và giả định

**Nguồn dữ liệu**
- Giao dịch là **mô phỏng** (seed 42); chỉ sản phẩm là dữ liệu thật của Tiki. Hạng khách do mock đổi ngẫu nhiên, không dựa trên chi tiêu.
- **Giá vốn là giả định** (§4.5) — mọi measure liên quan có hậu tố `_est`.
- Clickstream rút gọn (95% hành động của engine, ngoài phạm vi).
- Lỗi kiểm thử là lỗi **chèn** vào `raw` của batch 3.

**SCD và lịch sử**
- Snapshot-diff chỉ thấy **trạng thái cuối mỗi batch**: nhiều thay đổi trong một batch bị gộp.
- `effective_date` lấy từ `updated_at` của cả dòng; nếu hai thay đổi khác nhau cùng dòng ở hai ngày khác nhau trong một batch, phiên bản mới bắt đầu từ ngày sau. Batch càng nhỏ rủi ro càng thấp.
- Hạng trong mini-dimension lấy theo trạng thái khách **tại batch**, không tại ngày giao dịch; chi tiêu không loại dòng trả hàng; kho chỉ có lịch sử từ 01/01/2026.
- **Không có đổi giá / đổi danh mục thật** (engine không có hành động này): SCD2 giá và danh mục chỉ được chứng minh bằng ca có kiểm soát.
- Đến muộn không sửa hồi tố (DQ-23, xử lý thủ công); SCD3 chưa có quy tắc đến muộn/cùng ngày riêng; `scd1_hash` không phủ mọi cột SCD1; SCD1 làm mất lịch sử `original_price`, `discount_rate`.

**Mô hình và vận hành**
- Payment đến muộn → khóa `0` tạm thời (cập nhật ở batch sau); dòng "khóa 0" là thông tin, không phải lỗi.
- Bridge khuyến mãi chưa kiểm chứng ca nhiều voucher; cây danh mục có 28 nút tên tạm, chỉ 5/26 danh mục gốc có dữ liệu, closure dựng lại toàn bộ mỗi batch (đủ cho 77 nút).
- Điều phối bằng shell; chưa có scheduler tự chạy khi `last_day` tăng.
- Thí nghiệm hiệu năng chạy một máy, trạng thái ấm; chưa đo chi phí **ghi** của index/partition.

---

## 12. Cách chạy

```bash
# Khởi tạo kho: role, schema, DDL (stg, dw, mart, audit)
bash dw/sql/00_init/run_init.sh && bash dw/sql/run_ddl.sh

# Một batch ETL (chạy trong WSL bằng .venv của repo)
bash dw/etl/run.sh extract                 # B1: có thể thêm --until YYYY-MM-DD
bash dw/etl/run.sh transform --batch N     # B2: batch EXTRACTED mới nhất nếu bỏ --batch
bash dw/etl/run.sh load                    # B3–B6: batch TRANSFORMED nối tiếp mốc SUCCESS
bash dw/etl/run.sh load --reload           # nạp lại batch SUCCESS mới nhất (kiểm thử idempotent)

bash dashboard/run.sh                      # http://localhost:8501
bash dw/tests/run_tests.sh                 # T1–T7
```

Cấu hình qua biến môi trường (xem [config.py](../dw/etl/config.py)): `DW_SOURCE_URL`, `DW_TARGET_URL`, `MOCK_API`, `TIKI_DB`.

Kiểm tra nhanh sau khi nạp:

```sql
SELECT batch_id, status, watermark_from, watermark_to, message FROM audit.batch_log ORDER BY batch_id;
SELECT check_code, source_value, target_value, passed FROM audit.reconciliation WHERE batch_id = :b;
SELECT rule_code, severity, count(*) FROM audit.quarantine WHERE batch_id = :b GROUP BY 1, 2;
SELECT * FROM mart.v_consistency_check;          -- 21 kiểm tra, mong đợi toàn PASS
SELECT * FROM mart.v_data_freshness;             -- dữ liệu đến hết ngày nào, mart có cũ không
```
