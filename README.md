# Xây dựng kho dữ liệu cho sàn thương mại điện tử đa người bán

**Học viện Công nghệ Bưu chính Viễn thông — Khoa Viễn thông I**

**Tiểu luận môn Kho dữ liệu — Nhóm 05**

| | |
|---|---|
| Đề tài | Xây dựng kho dữ liệu cho sàn thương mại điện tử đa người bán |
| Giảng viên hướng dẫn | TS. Nguyễn Thị Thu Hiên |
| Lớp | DAE1408 - 20261 - 01 |
| Nhóm | 05 — Đỗ Hữu Mạnh, Đào Minh Nhật, Nguyễn Thiện Quang, Đỗ Ngọc Quý|
| Mã nguồn | <https://github.com/manhdh2108/e-commerce/tree/quybruno> |
| Công nghệ chính | Python 3.12 · PostgreSQL 15 · Docker · Streamlit · Plotly |

![Kiến trúc tổng thể](docs/images/etl_architecture.png)

## Mục lục

- [Xây dựng kho dữ liệu cho sàn thương mại điện tử đa người bán](#xây-dựng-kho-dữ-liệu-cho-sàn-thương-mại-điện-tử-đa-người-bán)
  - [Mục lục](#mục-lục)
  - [1. Giới thiệu bài toán](#1-giới-thiệu-bài-toán)
  - [2. Chức năng đã hoàn thiện](#2-chức-năng-đã-hoàn-thiện)
  - [3. Môi trường và công cụ](#3-môi-trường-và-công-cụ)
  - [4. Cài đặt và chạy chương trình](#4-cài-đặt-và-chạy-chương-trình)
    - [4.1. Cài đặt](#41-cài-đặt)
    - [4.2. Chuẩn bị dữ liệu nguồn](#42-chuẩn-bị-dữ-liệu-nguồn)
    - [4.3. Khởi tạo kho và chạy ETL](#43-khởi-tạo-kho-và-chạy-etl)
    - [4.4. Dashboard](#44-dashboard)
    - [4.5. Kiểm thử và đo hiệu năng](#45-kiểm-thử-và-đo-hiệu-năng)
  - [5. Cấu trúc thư mục](#5-cấu-trúc-thư-mục)
  - [6. Tài liệu dự án](#6-tài-liệu-dự-án)
  - [7. Thành viên nhóm và phân công công việc](#7-thành-viên-nhóm-và-phân-công-công-việc)

---

## 1. Giới thiệu bài toán

Một sàn TMĐT nhiều người bán vận hành **6 hệ thống nghiệp vụ độc lập**: catalog & người bán, khách hàng & đơn hàng,
kho vận, marketing, web analytics và tài chính. Mỗi hệ thống dùng mã và quy ước riêng (ví dụ kênh bán được ghi là
`Web/App/Livestream` ở hệ đơn hàng nhưng `WEB/APP/LIVESTREAM` ở hệ marketing), dữ liệu chỉ lưu trạng thái hiện tại nên
không trả lời được câu hỏi theo thời điểm trong quá khứ.

Dự án xây dựng một **kho dữ liệu** tích hợp các nguồn trên, lưu lịch sử thay đổi và phục vụ phân tích. Kho trả lời
5 câu hỏi phân tích:

| # | Câu hỏi |
|---|---|
| 1 | Doanh thu theo tháng, danh mục, người bán và kênh bán biến động như thế nào? |
| 2 | Sản phẩm và người bán nào đóng góp nhiều nhất; voucher ảnh hưởng ra sao đến giá trị đơn hàng? |
| 3 | Sản phẩm nào bán chạy nhưng tồn kho thấp, hoặc tồn nhiều nhưng ít bán? |
| 4 | Chi phí quảng cáo so với doanh thu theo tháng và kênh ra sao? |
| 5 | Doanh thu theo hạng người bán và giá niêm yết đúng tại thời điểm bán là bao nhiêu? |

**Nguồn dữ liệu**

- **Dữ liệu thật:** 3.532 sản phẩm thuộc 5 danh mục gốc, cào từ API công khai của Tiki.
- **Dữ liệu mô phỏng:** 33 bảng OLTP của 6 hệ thống, sinh theo từng ngày từ 01/01/2026 bằng công cụ Mock Studio do nhóm
  xây dựng (10.000 khách hàng, 481 người bán, 6 kho). Bộ sinh dùng seed cố định (42) nên chạy lại cho cùng dữ liệu.

**Luồng xử lý**

```text
Tiki API ──► crawler ──► SQLite ──┐
                                  ├──► Extract ──► raw ──► Transform ──► stg ──► Load ──► dw ──► mart ──► Dashboard
Mock Studio ──► OLTP (33 bảng) ───┘                      (kiểm tra DQ,              (SCD,         (MV,
                                                          cách ly lỗi)               đối soát)     KPI)
```

## 2. Chức năng đã hoàn thiện

| Phân hệ | Chức năng |
|---|---|
| **Thu thập dữ liệu** | Crawler Tiki: duyệt danh mục lá, phân trang, chống trùng sản phẩm bằng hash nội dung, tự thử lại khi lỗi mạng, chạy lại an toàn |
| **Mô phỏng nguồn** | Mock Studio: engine mô phỏng nghiệp vụ theo ngày cho 6 hệ thống; giao diện web để cấu hình kịch bản, lập kế hoạch, chạy/tạm dừng/tiếp tục |
| **Thiết kế kho** | Khảo sát nguồn và quy tắc tích hợp (M1); xác định grain và tháp phân tầng (M2); thiết kế vật lý galaxy schema gồm **3 fact, 14 dimension, 2 bridge** và từ điển dữ liệu (M3) |
| **Extract** | Trích xuất tăng dần theo watermark; mọi bảng đọc trong cùng một snapshot; tầng `raw` bất biến (chặn UPDATE/DELETE bằng trigger) |
| **Transform** | Chuẩn hóa kiểu, ánh xạ mã giữa các hệ thống, **20+ quy tắc chất lượng dữ liệu**; dòng lỗi được cách ly kèm lý do, dòng cảnh báo vẫn được nạp |
| **Load** | Dimension **SCD loại 1, 2, 3**; mini-dimension hồ sơ khách; bridge khuyến mãi và cây danh mục (closure table); đối soát nguồn – đích; toàn bộ batch là một transaction, lỗi thì rollback |
| **Fact** | `Fact_Order_Item` (giao dịch), `Fact_Inventory_Snapshot` (tồn kho cuối ngày, semi-additive), `Fact_Ad_Spend` (chi phí quảng cáo theo tháng); hai fact lớn partition theo tháng |
| **Mart** | 8 materialized view theo tháp phân tầng, KPI dùng chung, drill-across bán hàng – quảng cáo – tồn kho, view kiểm tra nhất quán |
| **Dashboard** | Chế độ *Thống kê*: Câu hỏi phân tích, Tổng quan, Bán hàng chi tiết, Tồn kho, Quảng cáo. Chế độ *Kỹ thuật*: phân tích theo 3 fact, lịch sử SCD, drill-across, chất lượng dữ liệu, hiệu năng. Mọi bảng xuất được CSV |
| **Giám sát** | Nhật ký batch, kết quả kiểm tra chất lượng, bảng cách ly lỗi và kết quả đối soát lưu trong schema `audit` |

**Kết quả kiểm thử** (báo cáo mục 4.4)

| Kịch bản | Kết quả |
|---|---|
| Đối soát tổng tiền sau khi nạp | Tổng nguồn hợp lệ = tổng fact = tổng báo cáo (sai lệch 0) |
| Nạp lại cùng một batch | Số dòng và tổng tiền fact không đổi |
| Tra khóa SCD 2 tại ngày đổi giá | Đơn trước ngày đổi gắn phiên bản cũ, từ ngày đổi gắn phiên bản mới |
| Sửa tên sản phẩm (SCD 1) | Không tăng số phiên bản của sản phẩm |
| Kiểm tra bridge khuyến mãi | Tổng weighting_factor mỗi nhóm = 1; tổng phân bổ = discount_amount |
| Drill-across có nhóm chỉ có một phía | Nhóm chỉ có doanh thu hoặc chỉ có chi phí vẫn xuất hiện và được gắn cờ |
| Chọn ngày bắt đầu lớn hơn ngày kết thúc | Dashboard từ chối và hiển thị thông báo lỗi |

Các kịch bản trên được tự động hóa trong bộ kiểm thử T1–T7 (`dw/tests/`): **58/58 PASS**
([báo cáo kiểm thử](docs/BAO_CAO_KIEM_THU_T1_T7.md)).

**Kết quả đánh giá hiệu năng** (báo cáo Chương V, bảng fact nhân bản 5,74 triệu dòng, đo bằng `EXPLAIN (ANALYZE, BUFFERS)`)

| Kỹ thuật | Thời gian: baseline → biến thể | Buffers: baseline → biến thể | Nhận xét |
|---|---|---|---|
| Materialized View (BM01) | 8.200,7 → 2,08 ms (≈ ×3.939) | 157.483 → 8 | Hiệu quả lớn nhất; đổi lại tốn dung lượng và phải refresh |
| Partition theo tháng (BM02) | 283,8 → 337,9 ms (×0,84) | 157.479 → 13.229 | Partition pruning đúng, giảm ~11,9 lần dữ liệu phải đọc nhưng chưa nhanh hơn về thời gian trong lượt đo này |
| Index B-tree ghép (BM03) | 253,0 → 131,4 ms (≈ ×1,93) | 157.465 → 855 | Cải thiện vừa phải với truy vấn rất chọn lọc |

## 3. Môi trường và công cụ

| Thành phần | Phiên bản | Ghi chú |
|---|---|---|
| Hệ điều hành | Windows 10/11 + WSL2 (Ubuntu 20.04) | Mock Studio, ETL, dashboard chạy trong WSL; crawler chạy được trên Windows |
| Python | 3.12 | Môi trường ảo `.venv` tại thư mục gốc |
| PostgreSQL | 15 | Image `postgres:15-alpine`, chạy bằng Docker |
| Docker Desktop | 28.x | Kèm Docker Compose |
| DBeaver / `psql` | bất kỳ | Tùy chọn, dùng để xem dữ liệu và chạy câu SQL demo |

**Thư viện Python**

| Thư viện | Phiên bản | Dùng cho | Khai báo trong |
|---|---|---|---|
| requests | ≥ 2.31 | Crawler | `requirements.txt` |
| SQLAlchemy | 2.x | Mock Studio | `scripts/requirements-mock.txt` |
| psycopg[binary] | ≥ 3.2 | Mock Studio, ETL, dashboard | `scripts/requirements-mock.txt` |
| fastapi | ≥ 0.115 | API của Mock Studio | `scripts/requirements-mock.txt` |
| uvicorn | ≥ 0.30 | Web server của Mock Studio | `scripts/requirements-mock.txt` |
| streamlit | 1.50.0 | Dashboard | `dashboard/requirements.txt` |
| plotly | 6.3.0 | Biểu đồ | `dashboard/requirements.txt` |
| pandas | 2.3.2 | Xử lý bảng trên dashboard | `dashboard/requirements.txt` |

## 4. Cài đặt và chạy chương trình

Các lệnh dưới đây chạy trong WSL, tại thư mục gốc của repo.

### 4.1. Cài đặt

```bash
git clone -b quybruno https://github.com/manhdh2108/e-commerce.git
cd e-commerce

python3.12 -m venv .venv
.venv/bin/pip install -r scripts/requirements-mock.txt -r dashboard/requirements.txt

docker compose -p scripts -f scripts/compose.mock.yaml up -d      # khởi động PostgreSQL
```

**Thông số kết nối mặc định** (chỉ dùng cho môi trường local):

| Dịch vụ | Địa chỉ | Tài khoản |
|---|---|---|
| PostgreSQL | `127.0.0.1:55432` | quản trị `mock` / `local_mock_only` |
| Database `mock_oltp` (nguồn) | | ETL đọc bằng `dw_reader` / `dw_reader_local` (chỉ đọc) |
| Database `dwh` (kho) | | ETL ghi bằng `dw_etl` / `dw_etl_local`; dashboard đọc bằng `dw_analyst` / `dw_analyst_local` |
| Mock Studio | <http://localhost:8765> | |
| Dashboard | <http://localhost:8501> | |

### 4.2. Chuẩn bị dữ liệu nguồn

Chọn **một** trong hai cách.

**Cách A — Khôi phục dữ liệu mẫu có sẵn** (nhanh, khuyên dùng khi chấm bài):

```bash
docker exec -i scripts-mock-postgres-1 pg_restore -U mock --no-owner --no-privileges -d mock_oltp \
  < data/oltp_export/mock_oltp.dump
```

**Cách B — Cào và sinh lại từ đầu** (mỗi ngày mô phỏng mất khoảng 15 phút):

```bash
python scripts/crawl_tiki.py --category-ids 1789,1520,931,4384,15078   # cào Tiki → data/tiki_crawl.db
bash scripts/mock_runner/start_all.sh     # chạy Mock Studio + sinh dữ liệu từng ngày
bash scripts/mock_runner/stop_all.sh      # dừng; chạy lại start_all.sh để tiếp tục từ ngày đã xong
```

Cấu hình mô phỏng: settings `docs/mock-design/examples/settings/medium-ecommerce.json`; kịch bản
`dw-lite-2026.json` (01/01–24/01/2026) và `dw-scd-2026.json` (từ 25/01/2026, có thay đổi hạng/tỉnh/tên phục vụ SCD và
quảng cáo đa kênh) trong `docs/mock-design/examples/scenarios/`.

### 4.3. Khởi tạo kho và chạy ETL

```bash
bash dw/sql/00_init/run_init.sh           # tạo role, database dwh, các schema raw/stg/dw/mart/audit/bench
bash dw/sql/run_ddl.sh                    # tạo bảng, view, materialized view (chạy lại không lỗi)

bash dw/etl/run.sh extract                # OLTP → raw (in ra batch_id N)
bash dw/etl/run.sh transform --batch N    # raw → stg, kiểm tra chất lượng, cách ly lỗi
bash dw/etl/run.sh load                   # stg → dw, đối soát, refresh mart
```

Khi nguồn có thêm ngày mới, lặp lại ba bước `extract` → `transform --batch N` → `load`.
Kiểm tra trạng thái batch:

```bash
docker exec -i scripts-mock-postgres-1 psql -U mock -d dwh -c \
  "SELECT batch_id, status, watermark_from, watermark_to FROM audit.batch_log ORDER BY batch_id"
```

### 4.4. Dashboard

```bash
bash dashboard/run.sh                     # mở http://localhost:8501
bash dashboard/run.sh stop                # dừng
```

### 4.5. Kiểm thử và đo hiệu năng

```bash
bash dw/tests/run_tests.sh --quick        # kiểm thử chỉ đọc, khoảng 20 giây
bash dw/tests/run_tests.sh                # đầy đủ T1–T7, khoảng 5 phút
bash bench/run.sh                         # thí nghiệm BM01–BM03, kết quả ở bench/results/
```

Kiểm thử in bảng PASS/FAIL và trả mã thoát khác 0 nếu có lỗi. Các câu SQL minh họa (OLAP, MV, index, partition,
cách ly lỗi) nằm trong `dw/demo_sql/`, mở bằng DBeaver và chạy từng câu.

## 5. Cấu trúc thư mục

```text
e-commerce/
├── README.md
├── requirements.txt                  # thư viện cho crawler
├── scripts/
│   ├── crawl_tiki.py                 # crawler Tiki → SQLite
│   ├── compose.mock.yaml             # PostgreSQL 15 (Docker Compose)
│   ├── requirements-mock.txt         # thư viện cho Mock Studio và ETL
│   ├── mock_platform/                # Mock Studio: engine mô phỏng 6 hệ thống, API, giao diện web
│   └── mock_runner/                  # chạy mô phỏng tự động (start_all.sh, pipeline.py)
├── dw/
│   ├── sql/
│   │   ├── 00_init/                  # role, database, schema
│   │   ├── 05_profiling/             # khảo sát nguồn, kiểm tra grain
│   │   ├── 20_stg/                   # tầng staging và bảng ánh xạ mã
│   │   ├── 30_dw/                    # dim_date, các dimension, 3 bảng fact
│   │   ├── 40_mart/                  # materialized view, KPI, drill-across
│   │   └── 50_audit/                 # nhật ký batch, cách ly lỗi, đối soát, từ điển dữ liệu
│   ├── etl/                          # extract.py · transform.py · load.py · config.py · mappings/*.csv
│   ├── tests/                        # run_tests.py (T1–T7), test_scd_load.py, test_mart.sql, measure_*.sql
│   ├── demo_sql/                     # câu SQL minh họa cho buổi báo cáo
│   └── tools/                        # xuất từ điển dữ liệu ra Markdown
├── dashboard/
│   ├── app.py                        # khung ứng dụng, điều hướng giữa các màn hình
│   ├── questions.py                  # màn hình 5 câu hỏi phân tích
│   ├── stats.py, fact_tabs.py        # màn hình thống kê và phân tích theo fact
│   └── test_app.py                   # kiểm thử dashboard
├── bench/                            # run_bench.py và kết quả đo (results/)
├── data/oltp_export/                 # dữ liệu mẫu: bản pg_dump 33 bảng OLTP
└── docs/                             # tài liệu thiết kế, báo cáo, nhật ký thực hiện (mục 6)
```

## 6. Tài liệu dự án

| Tài liệu | Nội dung |
|---|---|
| [MASTER_BLUEPRINT.md](docs/MASTER_BLUEPRINT.md) | Tổng quan kiến trúc và thiết kế kho (có bản [HTML](docs/MASTER_BLUEPRINT.html)) |
| [M1_KHAO_SAT_NGUON_CHU_DE_TICH_HOP.md](docs/M1_KHAO_SAT_NGUON_CHU_DE_TICH_HOP.md) | Khảo sát nguồn, chủ đề và quy tắc tích hợp |
| [M2_GRAIN_PHAN_TANG.md](docs/M2_GRAIN_PHAN_TANG.md) | Grain của các fact và tháp phân tầng |
| [M3_THIET_KE_VAT_LY_STAR_SCHEMA.md](docs/M3_THIET_KE_VAT_LY_STAR_SCHEMA.md) · [M3_TU_DIEN_DU_LIEU.md](docs/M3_TU_DIEN_DU_LIEU.md) | Thiết kế vật lý và từ điển dữ liệu |
| [OLTP_SCHEMA.md](docs/OLTP_SCHEMA.md) · [OLTP_ERD.md](docs/OLTP_ERD.md) | Schema và sơ đồ quan hệ của 6 hệ thống nguồn |
| [DATA_GENERATION_RULES.md](docs/DATA_GENERATION_RULES.md) | Luật sinh dữ liệu mô phỏng |
| [ETL_VA_XAY_DUNG_KHO_DU_LIEU.md](docs/ETL_VA_XAY_DUNG_KHO_DU_LIEU.md) | Quy trình ETL và xây dựng kho |
| [BAO_CAO_KIEM_THU_T1_T7.md](docs/BAO_CAO_KIEM_THU_T1_T7.md) | Báo cáo kiểm thử |
| [implementation/](docs/implementation/README.md) | Nhật ký thực hiện từng bước kèm bằng chứng chạy thật |

## 7. Thành viên nhóm và phân công công việc

**Nhóm 05 — Lớp DAE1408 - 20261 - 01 — GVHD: TS. Nguyễn Thị Thu Hiên**

| STT | Họ và tên | MSSV | Vai trò chính | Công việc được giao |
|:---:|---|---|---|---|
| 1 | Đỗ Hữu Mạnh | B23DCKD042 | Phụ trách dữ liệu đầu vào | Phân tích nghiệp vụ sàn TMĐT đa người bán (Buyer, Seller, Order, Payment, Promotion...); thiết kế lược đồ CSDL nguồn (OLTP) chuẩn hóa 3NF; thiết kế kịch bản và phát sinh bộ dữ liệu (dữ liệu giao dịch, dữ liệu biến đổi theo thời gian); tham gia kiểm thử dữ liệu đầu vào |
| 2 | Đào Minh Nhật | B23DCKD048 | Kiểm thử dữ liệu và viết tài liệu | Xây dựng bộ test case và kiểm thử luồng dữ liệu từ OLTP sang kho dữ liệu (đối soát số lượng bản ghi, kiểm tra dữ liệu lỗi/thiếu); thực hiện kịch bản kiểm thử Dashboard và báo cáo OLAP; trình bày, định dạng và viết nội dung tiểu luận |
| 3 | Nguyễn Thiện Quang | B23DCKD056 | Thiết kế kiến trúc Data Warehouse | Viết đề cương, phân rã bài toán nghiệp vụ và xác định bộ chỉ số KPI; thiết kế mô hình dữ liệu đa chiều (Star/Galaxy Schema, các bảng Fact và Dimension), xác định độ hạt (Grain) và chiến lược SCD cho từng thực thể; đề xuất kịch bản thực nghiệm hiệu năng; tổng hợp, biên tập và hoàn thiện tiểu luận |
| 4 | Đỗ Ngọc Quý | B23DCKD058 | Nhóm trưởng, phụ trách chính triển khai kỹ thuật ETL | Triển khai vật lý kho dữ liệu và các luồng tích hợp, biến đổi dữ liệu (ETL/OLAP) theo thiết kế; cấu hình kỹ thuật tối ưu truy vấn (chỉ mục, phân vùng bảng, kế hoạch thực thi); viết truy vấn phân tích đa chiều và xây dựng Dashboard; thiết lập môi trường đo kiểm và chạy thực nghiệm hiệu năng; quản lý phiên bản (Git) và rà soát mã nguồn |


