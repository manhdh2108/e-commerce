-- TAB: [P6] Benchmark BM01–BM03 (mục 5.2–5.4 của báo cáo)
-- Chạy trên database dwh (DBeaver hoặc psql). Dữ liệu nhân bản nằm ở schema bench, dựng bằng `bash bench/run.sh setup`
-- (seed 42): bench.foi_* ≈ 2 triệu dòng bán hàng, bench.inv_* ≈ 6,6 triệu dòng tồn kho.
--
-- Cách demo:
--   * Bôi đen MỘT câu EXPLAIN rồi chạy; đọc dòng "Execution Time" ở cuối kế hoạch.
--   * Chạy mỗi câu 2 lần, lấy lần thứ 2 (lần đầu còn đọc đĩa vào bộ nhớ đệm; báo cáo đo ở trạng thái ấm).
--   * Số trong báo cáo là trung vị 15 lượt đo; khi demo chỉ cần đúng cỡ và đúng chiều nhanh/chậm.
--   * Mock đang chạy sẽ làm thời gian dao động; nếu cần số ổn định thì tạm dừng worker Mock trong lúc demo.
--   * Cuối file có câu đọc kết quả đã đo (bench.bm_result) để đối chiếu với bảng 5.1–5.3.

-- ======================================================================================================
-- 0. Quy mô dữ liệu thí nghiệm
-- ======================================================================================================
SELECT c.relname AS bang, c.reltuples::bigint AS so_dong_uoc_tinh, pg_size_pretty(pg_total_relation_size(c.oid)) AS dung_luong
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'bench' AND c.relname IN ('foi_noidx', 'inv_plain', 'foi_idx_seller', 'foi_idx_seller_date', 'foi_idx_date_seller')
ORDER BY 1;


-- ======================================================================================================
-- BM01 — MATERIALIZED VIEW: tổng hợp trực tiếp fact  vs  đọc kết quả đã tính sẵn
-- ======================================================================================================

-- Q1a (A) Doanh thu tháng × danh mục, tổng hợp TRỰC TIẾP trên ~2 triệu dòng.  Báo cáo: ~6.170 ms
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT d.month_key, f.category_key, sum(f.net_revenue) AS net_revenue, sum(f.quantity) AS quantity,
       count(DISTINCT f.order_id) AS order_count
FROM bench.foi_noidx f JOIN dw.dim_date d USING (date_key)
GROUP BY 1, 2 ORDER BY 1, 2;

-- Q1a (B) Cùng kết quả, đọc từ MV.  Báo cáo: ~2,5 ms  →  nhanh ~2.481 lần
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT month_key, category_key, net_revenue, quantity, order_count
FROM bench.mv_sales_month_category_scaled ORDER BY 1, 2;

-- Q1b (A) Cùng câu hỏi trên dữ liệu THẬT của kho (fact nhỏ).  Báo cáo: ~4,4 ms
-- Lưu ý: báo cáo đo khi fact có 1.195 dòng; kho hiện đã lớn hơn nên số đo hôm nay có thể cao hơn một chút.
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT d.month_key, f.category_key, sum(f.net_revenue), sum(f.quantity)
FROM dw.fact_order_item f JOIN dw.dim_date d USING (date_key)
GROUP BY 1, 2 ORDER BY 1, 2;

-- Q1b (B) Đọc MV của mart.  Báo cáo: ~1,05 ms  →  chỉ nhanh ~4 lần, lợi tuyệt đối vài ms
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT month_key, category_key, sum(net_revenue), sum(quantity)
FROM mart.mv_sales_month_category GROUP BY 1, 2 ORDER BY 1, 2;

-- Q1c (A) Tồn cuối tháng & bình quân × danh mục, trực tiếp trên ~6,6 triệu dòng tồn kho.  Báo cáo: ~2.012 ms
--         (semi-additive: tồn cuối = ngày cuối tháng, KHÔNG cộng qua ngày)
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
WITH daily AS (SELECT f.date_key, d.month_key, f.category_key, sum(f.quantity_on_hand) AS on_hand, sum(f.qty_sold) AS sold
               FROM bench.inv_plain f JOIN dw.dim_date d USING (date_key) GROUP BY 1, 2, 3)
SELECT month_key, category_key, (array_agg(on_hand ORDER BY date_key DESC))[1] AS end_on_hand,
       round(avg(on_hand), 2) AS avg_on_hand, sum(sold) AS qty_sold
FROM daily GROUP BY 1, 2 ORDER BY 1, 2;

-- Q1c (B) Đọc MV.  Báo cáo: ~2,5 ms  →  nhanh ~793 lần
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT month_key, category_key, end_on_hand, avg_on_hand, qty_sold
FROM bench.mv_inventory_month_category_scaled ORDER BY 1, 2;

-- Chi phí của MV: thời gian dựng/refresh và dung lượng.  Báo cáo: ~10 s và ~2,7 s
SELECT object_name, kind, row_count, size_mb, build_seconds
FROM bench.bm_object WHERE object_name LIKE 'mv_%' ORDER BY 1;

-- MV chỉ là một câu GROUP BY được lưu sẵn kết quả
SELECT pg_get_viewdef('bench.mv_sales_month_category_scaled'::regclass, true);

-- (Tùy chọn, mất ~10 giây) Cho thấy chi phí refresh trực tiếp:
-- REFRESH MATERIALIZED VIEW CONCURRENTLY bench.mv_sales_month_category_scaled;


-- ======================================================================================================
-- BM02 — PARTITION THEO THÁNG: bảng thường (inv_plain, foi_noidx)  vs  bảng phân vùng (inv_part, foi_part)
--        Cùng dữ liệu, cùng khóa chính và index tương ứng.
-- ======================================================================================================

-- Bảng phân vùng gồm những partition nào? (12 tháng 2026 + default)
SELECT parent.relname AS bang, count(*) AS so_partition
FROM pg_inherits i JOIN pg_class parent ON parent.oid = i.inhparent
WHERE parent.relname IN ('inv_part', 'foi_part') AND parent.relnamespace = 'bench'::regnamespace
GROUP BY 1;

-- Q2a Tồn kho theo ngày trong 1 tháng.  Báo cáo: thường ~208 ms, partition ~154 ms  →  ×1,35
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT date_key, sum(quantity_on_hand), sum(qty_sold) FROM bench.inv_plain
WHERE date_key BETWEEN 20260601 AND 20260630 GROUP BY 1 ORDER BY 1;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)   -- kế hoạch chỉ còn partition inv_part_202606 (partition pruning)
SELECT date_key, sum(quantity_on_hand), sum(qty_sold) FROM bench.inv_part
WHERE date_key BETWEEN 20260601 AND 20260630 GROUP BY 1 ORDER BY 1;

-- Q2b Tồn kho 1 ngày.  Báo cáo: ~10,6 ms vs ~11,2 ms  →  ×0,95 (KHÔNG lợi: cả hai đã dùng index khóa chính)
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT warehouse_key, sum(quantity_on_hand), sum(quantity_available) FROM bench.inv_plain
WHERE date_key = 20260615 GROUP BY 1 ORDER BY 1;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT warehouse_key, sum(quantity_on_hand), sum(quantity_available) FROM bench.inv_part
WHERE date_key = 20260615 GROUP BY 1 ORDER BY 1;

-- Q2c Doanh thu 1 tháng, KHÔNG có index.  Báo cáo: ~315 ms vs ~107 ms  →  ×2,96 (lợi rõ nhất)
--     Bảng thường phải Seq Scan cả năm; bảng phân vùng chỉ đọc foi_part_202606.
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT category_key, sum(net_revenue), sum(quantity) FROM bench.foi_noidx
WHERE date_key BETWEEN 20260601 AND 20260630 GROUP BY 1 ORDER BY 1;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT category_key, sum(net_revenue), sum(quantity) FROM bench.foi_part
WHERE date_key BETWEEN 20260601 AND 20260630 GROUP BY 1 ORDER BY 1;

-- Q2d Quét CẢ NĂM, không lọc ngày.  Báo cáo: ~701 ms vs ~836 ms  →  ×0,84 (partition CHẬM hơn)
--     Không có điều kiện để cắt tỉa: phải Append toàn bộ 13 partition.
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(quantity_on_hand), sum(qty_sold), count(*) FROM bench.inv_plain;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(quantity_on_hand), sum(qty_sold), count(*) FROM bench.inv_part;


-- ======================================================================================================
-- BM03 — INDEX B-TREE: 4 bản sao cùng dữ liệu, mỗi bản một phương án index
--   foi_noidx            : không index
--   foi_idx_seller       : (seller_key)
--   foi_idx_seller_date  : (seller_key, date_key)
--   foi_idx_date_seller  : (date_key, seller_key)
--   seller_key = 129 là người bán có số dòng trung vị (~4.000 dòng), dùng đúng như lúc đo.
-- ======================================================================================================

-- Q3a Một người bán trong một tháng.  Báo cáo: 286 / 8,1 / 1,5 / 2,6 ms  →  (seller_key, date_key) tốt nhất ×189
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)   -- Không index: Seq Scan toàn bảng
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_noidx
WHERE seller_key = 129 AND date_key BETWEEN 20260601 AND 20260630;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)   -- Index (seller_key): tìm đúng người bán, rồi lọc ngày từng dòng
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_seller
WHERE seller_key = 129 AND date_key BETWEEN 20260601 AND 20260630;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)   -- Index (seller_key, date_key): nhảy thẳng tới đúng người bán + đúng tháng
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_seller_date
WHERE seller_key = 129 AND date_key BETWEEN 20260601 AND 20260630;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)   -- Index (date_key, seller_key): phải quét cả tháng trong index rồi lọc người bán
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_date_seller
WHERE seller_key = 129 AND date_key BETWEEN 20260601 AND 20260630;

-- Q3b Một người bán cả năm.  Báo cáo: (seller_key) ×29,2 và (seller_key, date_key) ×29,6 gần như nhau;
--     (date_key, seller_key) chỉ ×19,7: câu hỏi không lọc ngày nên không dùng được cột đầu của index,
--     PostgreSQL phải quét toàn bộ index rồi lọc seller_key (vẫn nhanh hơn quét bảng vì index nhỏ hơn bảng).
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_noidx WHERE seller_key = 129;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_seller WHERE seller_key = 129;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_seller_date WHERE seller_key = 129;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_date_seller WHERE seller_key = 129;

-- Q3c Toàn sàn trong 1 tuần, không lọc người bán.  Báo cáo: chỉ (date_key, seller_key) giúp, ×6,4;
--     hai index bắt đầu bằng seller_key không dùng được.
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_noidx WHERE date_key BETWEEN 20260601 AND 20260607;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_seller_date WHERE date_key BETWEEN 20260601 AND 20260607;

EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT sum(net_revenue), sum(quantity), count(*) FROM bench.foi_idx_date_seller WHERE date_key BETWEEN 20260601 AND 20260607;

-- Chi phí của index: dung lượng so với bảng.  Báo cáo: 13,5–16,9 MB trên bảng 431 MB
SELECT c.relname AS bang, i.indexrelid::regclass AS index,
       pg_size_pretty(pg_relation_size(i.indexrelid)) AS dung_luong_index,
       pg_size_pretty(pg_relation_size(c.oid)) AS dung_luong_bang
FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid
WHERE c.relnamespace = 'bench'::regnamespace AND c.relname LIKE 'foi_idx%' AND NOT i.indisprimary
ORDER BY 1;


-- ======================================================================================================
-- Đối chiếu: kết quả đã đo (trung vị 15 lượt, 3 lượt làm nóng) — chính là số trong bảng 5.1–5.3
-- ======================================================================================================
SELECT experiment, query_id, variant, median_ms, p95_ms, speedup, hash_match
FROM bench.bm_result
WHERE run_id = (SELECT max(run_id) FROM bench.bm_run)
ORDER BY experiment, query_id, is_baseline DESC, variant;
