# Kho dữ liệu sàn thương mại điện tử đa người bán — Nhóm 5 (PTIT)

Bài tập lớn môn Kho dữ liệu. Dữ liệu sản phẩm **thật** (cào từ Tiki) kết hợp sáu hệ thống nghiệp vụ **mô phỏng**
(Mock Studio) → ETL → kho dữ liệu PostgreSQL (galaxy schema: 3 fact, 14 dimension, 2 bridge) → mart/KPI → dashboard Streamlit.

![Kiến trúc ETL](docs/images/etl_architecture.png)

## 1. Mục đích bài toán và các chức năng đã hoàn thiện

**Bài toán.** Một sàn TMĐT nhiều người bán có dữ liệu nằm rải rác ở sáu hệ thống nguồn (catalog & người bán, đơn hàng,
kho vận, marketing, web analytics, tài chính), mỗi hệ thống dùng mã và quy ước riêng. Kho dữ liệu tích hợp các nguồn này,
lưu lịch sử thay đổi và trả lời 5 câu hỏi phân tích:

1. Doanh thu theo tháng, danh mục, người bán và kênh bán biến động như thế nào?
2. Sản phẩm và người bán nào đóng góp nhiều nhất; voucher ảnh hưởng ra sao đến giá trị đơn hàng?
3. Sản phẩm nào bán chạy nhưng tồn kho thấp, hoặc tồn nhiều nhưng ít bán?
4. Chi phí quảng cáo so với doanh thu theo tháng và kênh ra sao?
5. Doanh thu theo hạng người bán và giá niêm yết đúng tại thời điểm bán là bao nhiêu?

**Chức năng đã hoàn thiện**

| Thành phần | Nội dung |
|---|---|
| Thu thập dữ liệu thật | Crawler Tiki (`scripts/crawl_tiki.py`): 3.532 sản phẩm thuộc 5 danh mục gốc, lưu SQLite, chống trùng, chạy lại an toàn |
| Sinh dữ liệu nguồn | Mock Studio (`scripts/mock_platform/`): mô phỏng theo ngày 33 bảng OLTP của 6 hệ thống, seed 42 nên tái lập được; có giao diện web điều khiển |
| Thiết kế kho | Khảo sát nguồn (M1), xác định grain và phân tầng (M2), thiết kế vật lý star/galaxy schema + từ điển dữ liệu (M3) |
| ETL | Extract theo watermark (snapshot nhất quán), Transform với 20+ quy tắc chất lượng dữ liệu và cách ly dòng lỗi, Load dimension SCD1/SCD2/SCD3, mini-dimension, bridge khuyến mãi và cây danh mục, đối soát nguồn – đích; mọi batch ghi log vào `audit` |
| Fact | `Fact_Order_Item` (giao dịch), `Fact_Inventory_Snapshot` (snapshot tồn kho ngày, semi-additive), `Fact_Ad_Spend` (chi phí quảng cáo theo tháng) |
| Mart | 8 materialized view theo tháp phân tầng, KPI dùng chung, drill-across bán hàng – quảng cáo – tồn kho, view kiểm tra nhất quán |
| Dashboard | Streamlit + Plotly: chế độ Thống kê (5 câu hỏi phân tích, tổng quan, tồn kho, quảng cáo) và chế độ Kỹ thuật (phân tích theo từng fact, lịch sử SCD, drill-across, chất lượng dữ liệu, hiệu năng); xuất CSV |
| Hiệu năng | Thí nghiệm BM01 (materialized view), BM02 (partition theo tháng), BM03 (index ghép) trên ~2 triệu và ~6,6 triệu dòng |
| Kiểm thử | Bộ T1–T7 (mô hình, dữ liệu, cập nhật idempotent, lịch sử SCD, báo cáo, hiệu năng, tái lập): 58/58 PASS |

Tài liệu chính (tiếng Việt): tổng quan thiết kế [docs/MASTER_BLUEPRINT.md](docs/MASTER_BLUEPRINT.md),
kế hoạch xây dựng [docs/DW_BUILD_PLAN.md](docs/DW_BUILD_PLAN.md), nhật ký từng bước [docs/implementation/README.md](docs/implementation/README.md),
báo cáo kiểm thử [docs/BAO_CAO_KIEM_THU_T1_T7.md](docs/BAO_CAO_KIEM_THU_T1_T7.md).

## 2. Môi trường, cài đặt và cách chạy

### 2.1. Môi trường và phiên bản

| Thành phần | Phiên bản |
|---|---|
| Hệ điều hành | Windows 10/11 + WSL2 Ubuntu 20.04 (Mock Studio, ETL, dashboard chạy trong WSL; crawler chạy được trên Windows) |
| Python | 3.12 |
| PostgreSQL | 15 (image `postgres:15-alpine`, chạy bằng Docker) |
| Docker | Docker Desktop 28.x (có Docker Compose) |
| Thư viện Python | `requests` ≥ 2.31 · `psycopg[binary]` ≥ 3.2 · `SQLAlchemy` 2.x · `fastapi` ≥ 0.115 · `uvicorn` ≥ 0.30 · `streamlit` 1.50.0 · `plotly` 6.3.0 · `pandas` 2.3.2 |
| Công cụ xem dữ liệu (tùy chọn) | DBeaver hoặc `psql` |

Các file khai báo thư viện: `requirements.txt` (crawler), `scripts/requirements-mock.txt` (Mock Studio + ETL),
`dashboard/requirements.txt` (dashboard).

### 2.2. Cài đặt

```bash
# trong WSL, từ thư mục gốc repo
python3.12 -m venv .venv
.venv/bin/pip install -r scripts/requirements-mock.txt -r dashboard/requirements.txt

# Khởi động PostgreSQL (cổng 127.0.0.1:55432, user mock / mật khẩu local_mock_only)
docker compose -p scripts -f scripts/compose.mock.yaml up -d
```

PostgreSQL có ba database: `mock_oltp` (nguồn OLTP), `mock_control` (điều khiển Mock Studio), `dwh` (kho dữ liệu).

### 2.3. Chuẩn bị dữ liệu nguồn

**Cách nhanh — khôi phục bản export có sẵn** (33 bảng OLTP, [data/oltp_export/README.md](data/oltp_export/README.md)):

```bash
docker exec -i scripts-mock-postgres-1 pg_restore -U mock --no-owner --no-privileges -d mock_oltp < data/oltp_export/mock_oltp.dump
```

**Cách đầy đủ — cào và sinh lại từ đầu** (seed 42, cùng cấu hình → cùng dữ liệu):

```bash
python scripts/crawl_tiki.py --category-ids 1789,1520,931,4384,15078  # cào Tiki → data/tiki_crawl.db
bash scripts/mock_runner/start_all.sh     # Mock Studio (web http://localhost:8765) + worker + pipeline sinh dữ liệu từng ngày
bash scripts/mock_runner/stop_all.sh      # dừng; chạy lại start_all.sh sẽ tiếp tục từ ngày đã xong
```

| Tham số mô phỏng | Giá trị |
|---|---|
| Settings (khách, người bán, kho, hãng vận chuyển) | `docs/mock-design/examples/settings/medium-ecommerce.json` — 10.000 khách, 481 người bán, 6 kho |
| Kịch bản 01/01 – 24/01/2026 | `docs/mock-design/examples/scenarios/dw-lite-2026.json` (~100 đơn/ngày) |
| Kịch bản từ 25/01/2026 | `docs/mock-design/examples/scenarios/dw-scd-2026.json` — thêm thay đổi hạng/tỉnh/tên (phục vụ SCD) và quảng cáo đa kênh, sinh bằng `scripts/mock_runner/make_dw_scd_config.py` |

### 2.4. Khởi tạo kho và chạy ETL

```bash
bash dw/sql/00_init/run_init.sh           # role (dw_reader, dw_etl, dw_analyst) + database dwh + các schema
bash dw/sql/run_ddl.sh                    # bảng stg, dimension, fact, audit, từ điển dữ liệu, mart (idempotent)

bash dw/etl/run.sh extract                # OLTP → raw.* (tạo batch mới, in batch_id N)
bash dw/etl/run.sh transform --batch N    # raw → stg, kiểm tra chất lượng, cách ly dòng lỗi
bash dw/etl/run.sh load                   # dimension/SCD, fact, đối soát; refresh mart khi batch SUCCESS
```

Khi nguồn có thêm ngày mới, lặp lại `extract` → `transform --batch N` → `load`. Trạng thái batch xem ở `audit.batch_log`,
log JSON ở `data/logs/etl.log`.

### 2.5. Dashboard, thí nghiệm hiệu năng, kiểm thử

```bash
bash dashboard/run.sh                     # http://localhost:8501 (role chỉ đọc dw_analyst); dừng: bash dashboard/run.sh stop
bash bench/run.sh                         # BM01–BM03, kết quả trong bench/results/ và bảng bench.bm_result
bash dw/tests/run_tests.sh --quick        # kiểm thử T1–T7 chỉ đọc (~20 giây)
bash dw/tests/run_tests.sh                # đầy đủ (~5 phút): thêm nạp lại batch (T3) và kiểm thử dashboard
```

Mã thoát ≠ 0 nếu có kiểm thử FAIL. Kết quả mẫu: `docs/implementation/evidence/11_kiem_thu_T1-T7.txt`.
Các câu SQL dùng khi demo nằm trong `dw/demo_sql/`, kịch bản demo ở [docs/KICH_BAN_DEMO.md](docs/KICH_BAN_DEMO.md).

## 3. Cấu trúc thư mục và file quan trọng

```text
e-commerce/
├── scripts/
│   ├── crawl_tiki.py              # crawler Tiki → SQLite
│   ├── compose.mock.yaml          # PostgreSQL 15 (Docker)
│   ├── mock_platform/             # Mock Studio: engine mô phỏng 6 hệ thống, API, giao diện web
│   └── mock_runner/               # chạy mô phỏng tự động cả năm (start_all.sh, pipeline.py)
├── dw/
│   ├── sql/
│   │   ├── 00_init/               # role, database, schema
│   │   ├── 05_profiling/          # khảo sát nguồn (M1), kiểm tra grain (M2)
│   │   ├── 20_stg/                # tầng staging + bảng ánh xạ mã
│   │   ├── 30_dw/                 # dim_date, các dimension, 3 fact (partition theo tháng)
│   │   ├── 40_mart/               # materialized view, KPI, drill-across, view kiểm tra nhất quán
│   │   └── 50_audit/              # batch log, cách ly lỗi, đối soát, từ điển dữ liệu
│   ├── etl/                       # extract.py, transform.py, load.py, config.py, mappings/*.csv
│   ├── tests/                     # run_tests.py (T1–T7), test_scd_load.py, test_mart.sql, measure_*.sql
│   ├── demo_sql/                  # câu SQL demo (OLAP, MV, index, partition, cách ly...)
│   └── tools/export_dictionary.py # xuất từ điển dữ liệu ra Markdown
├── dashboard/                     # app.py (khung), questions.py (5 câu hỏi), stats.py, fact_tabs.py, test_app.py
├── bench/                         # run_bench.py + kết quả đo (results/)
├── data/oltp_export/              # bản pg_dump 33 bảng OLTP
└── docs/
    ├── MASTER_BLUEPRINT.md        # tổng quan thiết kế (có bản .html)
    ├── M1_…, M2_…, M3_…           # khảo sát nguồn, grain & phân tầng, thiết kế vật lý, từ điển dữ liệu
    ├── OLTP_SCHEMA.md, OLTP_ERD.md, DATA_GENERATION_RULES.md   # thiết kế nguồn OLTP và luật sinh dữ liệu
    ├── DW_BUILD_PLAN.md, BAO_CAO_KIEM_THU_T1_T7.md, KICH_BAN_DEMO.md
    ├── implementation/            # nhật ký thực hiện từng bước + bằng chứng (evidence/)
    └── mock-design/               # thiết kế Mock Studio, file settings/kịch bản mẫu (examples/)
```

## 4. Thành viên nhóm và phân công

| STT | Họ và tên | MSSV | Công việc chính |
|---|---|---|---|
| 1 | Đỗ Ngọc Quý | B23DCKD058 |  |
| 2 | Đào Minh Nhật | B23DCKD048 |  |
| 3 | Đỗ Hữu Mạnh | B23DCKD042 |  |
| 4 | Nguyễn Thiện Quang | B23DCKD056 |  |
