"""Màn hình "Câu hỏi phân tích": mỗi tab trả lời một trong 5 câu hỏi phân tích đặt ra ở đầu bài.

1. Doanh thu theo tháng, danh mục, người bán và kênh bán biến động như thế nào?
2. Sản phẩm và người bán nào đóng góp nhiều nhất; voucher ảnh hưởng ra sao đến giá trị đơn hàng?
3. Sản phẩm nào bán chạy nhưng tồn kho thấp, hoặc tồn nhiều nhưng ít bán?
4. Chi phí quảng cáo so với doanh thu theo tháng và kênh ra sao?
5. Doanh thu theo hạng người bán và giá niêm yết đúng tại thời điểm bán là bao nhiêu?

Nguyên tắc: số cộng được đọc từ mart (mv_*); số đếm phân biệt và tỷ lệ tính lại từ fact hoặc từ tử/mẫu;
mỗi tab kết thúc bằng khung "Trả lời" sinh từ chính số liệu đang hiển thị.
"""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import common
from common import intf, num, q, short, vnd
from stats import BLUE, GREEN, GREY, ORANGE, PALETTE, PURPLE, RED, block, hbar, style

QUESTIONS = [
    "Doanh thu theo tháng, danh mục, người bán và kênh bán biến động như thế nào?",
    "Sản phẩm và người bán nào đóng góp nhiều nhất; voucher ảnh hưởng ra sao đến giá trị đơn hàng?",
    "Sản phẩm nào bán chạy nhưng tồn kho thấp, hoặc tồn nhiều nhưng ít bán?",
    "Chi phí quảng cáo so với doanh thu theo tháng và kênh ra sao?",
    "Doanh thu theo hạng người bán và giá niêm yết đúng tại thời điểm bán là bao nhiêu?",
]
TABS = ["① Biến động doanh thu", "② Đóng góp và voucher", "③ Bán chạy và tồn kho", "④ Quảng cáo và doanh thu",
        "⑤ Hạng và giá lúc bán"]


def pct(x, d=2):
    """Phần trăm kiểu Việt Nam: 12,3%."""
    return common.pct(x, d).replace(".", ",")


def dec(x, d=1):
    return f"{x:.{d}f}".replace(".", ",")


def tbl(df, name, caption=None, cfg=None):
    """Bảng có định dạng số theo ngôn ngữ trình duyệt, ô trống thay cho None, kèm nút xuất CSV."""
    if caption:
        st.caption(caption)
    df = df.copy()
    cfg = dict(cfg or {})
    for c in df.columns:
        if df[c].dtype == object and df[c].map(lambda v: v is None or isinstance(v, (int, float))).all() and df[c].notna().any():
            df[c] = pd.to_numeric(df[c])
        if c not in cfg and pd.api.types.is_numeric_dtype(df[c]) and not c.endswith("_id"):
            cfg[c] = st.column_config.NumberColumn(c, format="localized")
    st.dataframe(df, hide_index=True, column_config=cfg)
    st.download_button(f"⬇ Xuất CSV — {name}", df.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{name}.csv", mime="text/csv", key=f"csv_{name}")


def question(i):
    st.markdown(f"#### Câu hỏi {i + 1}. {QUESTIONS[i]}")


def answer(lines):
    st.markdown("##### Trả lời")
    with st.container(border=True):
        for t in lines:
            st.markdown(f"- {t}")


def chg(new, old):
    return None if old is None or pd.isna(old) or not old else new / old - 1


def pchg(x):
    return "—" if x is None or pd.isna(x) else f"{x * 100:+.1f}%".replace(".", ",")


@st.cache_data(ttl=300, show_spinner=False)
def months():
    """Các tháng có doanh thu, số ngày có dữ liệu bán hàng (để so sánh công bằng tháng chưa trọn)."""
    m = num(q("""SELECT k.month_key, dm.month_label AS thang, k.net_revenue AS doanh_thu, k.orders AS so_don, k.aov,
                        k.items AS so_mon, k.voucher_rate, dm.days_in_month, dm.last_date,
                        (SELECT count(DISTINCT f.date_key) FROM dw.fact_order_item f WHERE f.date_key / 100 = k.month_key) AS so_ngay
                 FROM mart.v_kpi_period k JOIN dw.dim_month dm USING (month_key)
                 WHERE k.period_level = 'Tháng' ORDER BY 1"""))
    through = q("SELECT data_through FROM mart.v_data_freshness").data_through.iloc[0]
    m["chua_tron"] = m.last_date > through
    m["nhan"] = [f"{t} (đến {through:%d/%m})" if p else t for t, p in zip(m.thang, m.chua_tron)]
    m["tb_ngay"] = m.doanh_thu / m.so_ngay
    return m


# ------------------------------------------------------------------------------------------------
# Câu 1 — Biến động doanh thu theo tháng × danh mục / người bán / kênh
# ------------------------------------------------------------------------------------------------
DIM_SQL = {
    "Danh mục": ("JOIN dw.dim_category c ON c.category_key = m.category_key "
                 "JOIN dw.dim_category r ON r.category_key = c.root_category_key", "r.category_name"),
    "Người bán": ("JOIN dw.dim_seller s ON s.seller_key = m.seller_key "
                  "JOIN dw.dim_seller cur ON cur.seller_id = s.seller_id AND cur.is_current",
                  "cur.shop_name || ' (#' || cur.seller_id || ')'"),
    "Kênh bán": ("JOIN dw.dim_channel ch ON ch.channel_key = m.channel_key", "ch.channel_name"),
}


def q1():
    question(0)
    m = months()
    if m.empty:
        st.info("Kho chưa có doanh thu.")
        return
    if m.chua_tron.any():
        st.caption("Tháng chưa trọn được so sánh bằng **doanh thu bình quân mỗi ngày có bán hàng**, "
                   "vì tổng doanh thu của tháng mới chạy vài ngày sẽ luôn thấp hơn.")
    last = m.iloc[-1]
    prev = m.iloc[-2] if len(m) > 1 else None
    cols = st.columns(4)
    cols[0].metric(f"Doanh thu {last.nhan}", short(last.doanh_thu), border=True)
    cols[1].metric("Bình quân mỗi ngày", short(last.tb_ngay),
                   None if prev is None else f"{pchg(chg(last.tb_ngay, prev.tb_ngay))} so với {prev.thang}", border=True)
    cols[2].metric("Giá trị mỗi đơn", vnd(last.aov),
                   None if prev is None else f"{pchg(chg(last.aov, prev.aov))} so với {prev.thang}", border=True)
    cols[3].metric("Số đơn mỗi ngày", f"{last.so_don / last.so_ngay:.0f}".replace(".", ","),
                   None if prev is None else f"{pchg(chg(last.so_don / last.so_ngay, prev.so_don / prev.so_ngay))} so với {prev.thang}",
                   border=True)

    dim = st.radio("Xem biến động theo", list(DIM_SQL), horizontal=True, key="q1_dim",
                   help="Áp dụng cho biểu đồ bên phải, bảng và biểu đồ theo ngày bên dưới.")
    left, right = st.columns([2, 3])
    with left:
        block("Doanh thu theo tháng", "Cột: tổng doanh thu tháng. Chấm cam: bình quân mỗi ngày.")
        fig = go.Figure()
        fig.add_bar(x=m.nhan, y=m.doanh_thu / 1e6, name="Tổng tháng (triệu đ)", marker_color=BLUE,
                    text=m.doanh_thu.map(short), textposition="outside", cliponaxis=False)
        fig.add_scatter(x=m.nhan, y=m.tb_ngay / 1e6, name="Bình quân ngày (triệu đ)", yaxis="y2", mode="markers+text",
                        marker=dict(color=ORANGE, size=14), text=m.tb_ngay.map(short), textposition="top center")
        fig.update_layout(yaxis=dict(title="Triệu đồng"), yaxis2=dict(overlaying="y", side="right", showgrid=False,
                                                                       rangemode="tozero", title="Triệu đồng/ngày"))
        st.plotly_chart(style(fig, 340, legend=True), key="q1_month")

    join, label = DIM_SQL[dim]
    g = num(q(f"""SELECT m.month_key, {label} AS nhom, sum(m.net_revenue) AS doanh_thu
                  FROM mart.mv_sales_day_product m {join} GROUP BY 1, 2"""))
    days = dict(zip(m.month_key, m.so_ngay))
    names = dict(zip(m.month_key, m.thang))
    g["tb_ngay"] = g.doanh_thu / g.month_key.map(days)
    tot = g.groupby("nhom").doanh_thu.sum().sort_values(ascending=False)
    top = tot.index[:10]
    g["nhom_hien"] = g.nhom.where(g.nhom.isin(top), "Khác")
    gp = g.groupby(["month_key", "nhom_hien"], as_index=False)[["doanh_thu", "tb_ngay"]].sum()
    gp["thang"] = gp.month_key.map(names)
    with right:
        block(f"Doanh thu bình quân mỗi ngày theo {dim.lower()} và tháng",
              "10 nhóm lớn nhất; phần còn lại gộp thành 'Khác'." if len(tot) > 10 else None)
        order = [x for x in list(top) + ["Khác"] if x in set(gp.nhom_hien)]
        fig = px.bar(gp, x="tb_ngay", y="nhom_hien", color="thang", orientation="h", barmode="group",
                     category_orders={"nhom_hien": order}, color_discrete_sequence=[GREY, BLUE, ORANGE, GREEN],
                     labels={"tb_ngay": "Doanh thu bình quân/ngày (đ)", "nhom_hien": "", "thang": "Tháng"})
        fig.update_yaxes(autorange="reversed")
        fig.update_traces(hovertemplate="%{y}<br>%{x:,.0f} đ/ngày")
        st.plotly_chart(style(fig, 340 if len(order) <= 5 else 460, legend=True), key=f"q1_dim_{dim}")

    # Bảng biến động giữa hai tháng gần nhất
    piv = g.pivot_table(index="nhom", columns="month_key", values="tb_ngay", aggfunc="sum").fillna(0)
    rev = g.pivot_table(index="nhom", columns="month_key", values="doanh_thu", aggfunc="sum").fillna(0)
    out = pd.DataFrame({dim: piv.index})
    for mk in rev.columns:
        out[f"Doanh thu {names[mk]}"] = rev[mk].values
    mks = list(piv.columns)
    if len(mks) >= 2:
        a, b = mks[-2], mks[-1]
        out[f"BQ/ngày {names[a]}"] = piv[a].values.round(0)
        out[f"BQ/ngày {names[b]}"] = piv[b].values.round(0)
        out["Thay đổi BQ/ngày"] = [None if x == 0 else round((y / x - 1) * 100, 1) for x, y in zip(piv[a], piv[b])]
    out["Tỷ trọng toàn kỳ (%)"] = (rev.sum(axis=1) / rev.values.sum() * 100).round(1).values
    out = out.sort_values("Tỷ trọng toàn kỳ (%)", ascending=False)
    tbl(out, f"q1_bien_dong_{dim}", "Thay đổi BQ/ngày tính theo %; trống khi tháng trước không có doanh thu.")

    block(f"Doanh thu từng ngày theo {dim.lower()}", "5 nhóm lớn nhất, đường là trung bình 7 ngày.")
    daily = num(q(f"""SELECT d.full_date AS ngay, {label} AS nhom, sum(m.net_revenue) AS doanh_thu
                      FROM mart.mv_sales_day_product m JOIN dw.dim_date d ON d.date_key = m.date_key {join}
                      GROUP BY 1, 2"""))
    daily = daily[daily.nhom.isin(tot.index[:5])]
    if len(daily):
        full = pd.MultiIndex.from_product([pd.date_range(daily.ngay.min(), daily.ngay.max()), tot.index[:5]], names=["ngay", "nhom"])
        daily = daily.assign(ngay=pd.to_datetime(daily.ngay)).set_index(["ngay", "nhom"]).reindex(full, fill_value=0).reset_index()
        daily["tb7"] = daily.groupby("nhom").doanh_thu.transform(lambda s: s.rolling(7, min_periods=1).mean()) / 1e6
        fig = px.line(daily, x="ngay", y="tb7", color="nhom", color_discrete_sequence=PALETTE,
                      labels={"ngay": "", "tb7": "Triệu đồng (TB 7 ngày)", "nhom": ""})
        fig.update_xaxes(tickformat="%d/%m")
        st.plotly_chart(style(fig, 300, legend=True), key=f"q1_daily_{dim}")

    lines = []
    if prev is not None:
        c = chg(last.tb_ngay, prev.tb_ngay)
        lines.append(f"Doanh thu bình quân mỗi ngày của **{last.nhan}** là {short(last.tb_ngay)}, "
                     f"{'tăng' if c >= 0 else 'giảm'} **{pchg(abs(c)).lstrip('+')}** so với {prev.thang} ({short(prev.tb_ngay)}/ngày).")
    else:
        lines.append(f"Kho mới có một tháng ({last.nhan}): doanh thu {short(last.doanh_thu)}, bình quân {short(last.tb_ngay)}/ngày.")
    lead = tot.index[0]
    lines.append(f"Theo {dim.lower()}, **{lead}** dẫn đầu với {tot.iloc[0] / tot.sum() * 100:.0f}% doanh thu toàn kỳ.")
    if len(mks) >= 2 and "Thay đổi BQ/ngày" in out:
        base = out[(out[f"BQ/ngày {names[mks[-2]]}"] > 0) & (out["Tỷ trọng toàn kỳ (%)"] >= 3)].dropna(subset=["Thay đổi BQ/ngày"])
        if len(base):
            up, dn = base.loc[base["Thay đổi BQ/ngày"].idxmax()], base.loc[base["Thay đổi BQ/ngày"].idxmin()]
            lines.append(f"Trong các nhóm chiếm từ 3% doanh thu, **{up[dim]}** tăng mạnh nhất ({pchg(up['Thay đổi BQ/ngày'] / 100)}) và "
                         f"**{dn[dim]}** giảm nhiều nhất ({pchg(dn['Thay đổi BQ/ngày'] / 100)}) tính theo bình quân ngày.")
    if m.chua_tron.any():
        lines.append(f"{m[m.chua_tron].nhan.iloc[0]} mới có {int(m[m.chua_tron].so_ngay.iloc[0])} ngày dữ liệu nên mức thay đổi "
                     "còn dao động; cần thêm dữ liệu để kết luận xu hướng.")
    answer(lines)


# ------------------------------------------------------------------------------------------------
# Câu 2 — Đóng góp của sản phẩm, người bán; ảnh hưởng của voucher tới giá trị đơn
# ------------------------------------------------------------------------------------------------
def q2():
    question(1)
    prod = num(q("""SELECT m.product_id, max(cur.product_name) AS san_pham, sum(m.net_revenue) AS doanh_thu, sum(m.quantity) AS so_mon
                    FROM mart.mv_sales_day_product m JOIN dw.dim_product cur ON cur.product_id = m.product_id AND cur.is_current
                    GROUP BY 1 ORDER BY 3 DESC"""))
    sell = num(q("""SELECT cur.seller_id, cur.shop_name AS cua_hang, cur.tier AS hang_hien_tai, sum(m.net_revenue) AS doanh_thu
                    FROM mart.mv_sales_day_product m JOIN dw.dim_seller s ON s.seller_key = m.seller_key
                    JOIN dw.dim_seller cur ON cur.seller_id = s.seller_id AND cur.is_current
                    GROUP BY 1, 2, 3 ORDER BY 4 DESC"""))
    if prod.empty:
        st.info("Kho chưa có doanh thu.")
        return
    total = prod.doanh_thu.sum()
    prod["tich_luy"] = prod.doanh_thu.cumsum() / total
    sell["tich_luy"] = sell.doanh_thu.cumsum() / total
    n50 = int((prod.tich_luy < 0.5).sum()) + 1
    n80 = int((prod.tich_luy < 0.8).sum()) + 1
    s50 = int((sell.tich_luy < 0.5).sum()) + 1

    cols = st.columns(4)
    cols[0].metric("Sản phẩm có doanh thu", intf(len(prod)), border=True)
    cols[1].metric("Số sản phẩm tạo 50% doanh thu", intf(n50), f"{n50 / len(prod) * 100:.1f}% số sản phẩm".replace(".", ","),
                   delta_color="off", border=True)
    cols[2].metric("Người bán có doanh thu", intf(len(sell)), border=True)
    cols[3].metric("Số người bán tạo 50% doanh thu", intf(s50), f"{s50 / len(sell) * 100:.1f}% số người bán".replace(".", ","),
                   delta_color="off", border=True)

    left, right = st.columns(2)
    with left:
        block("10 sản phẩm đóng góp nhiều nhất")
        t = prod.head(10).assign(san_pham=lambda x: x.san_pham.str.slice(0, 34))
        st.plotly_chart(hbar(t, "doanh_thu", "san_pham", GREEN, height=360), key="q2_prod")
    with right:
        block("10 người bán đóng góp nhiều nhất", "Màu theo hạng hiện tại.")
        t = sell.head(10).assign(cua_hang=lambda x: x.cua_hang.fillna("(không tên)").str.slice(0, 30))
        fig = px.bar(t, x="doanh_thu", y="cua_hang", color="hang_hien_tai", orientation="h", text=t.doanh_thu.map(short),
                     color_discrete_map={"Mall": PURPLE, "Preferred": ORANGE, "Normal": BLUE}, labels={"hang_hien_tai": "Hạng"})
        fig.update_traces(textposition="outside", cliponaxis=False)
        fig.update_yaxes(categoryorder="total ascending", title=None)
        fig.update_xaxes(visible=False, range=[0, float(t.doanh_thu.max()) * 1.35])
        st.plotly_chart(style(fig, 360, legend=True), key="q2_seller")

    block("Mức độ tập trung doanh thu (đường Pareto)",
          "Trục ngang: tỷ lệ sản phẩm/người bán xếp từ lớn đến nhỏ; trục dọc: phần doanh thu tích lũy.")
    par = pd.concat([pd.DataFrame({"ty_le": (prod.index + 1) / len(prod), "tich_luy": prod.tich_luy, "doi_tuong": "Sản phẩm"}),
                     pd.DataFrame({"ty_le": (sell.index + 1) / len(sell), "tich_luy": sell.tich_luy, "doi_tuong": "Người bán"})])
    fig = px.line(par, x="ty_le", y="tich_luy", color="doi_tuong", color_discrete_sequence=[GREEN, ORANGE],
                  labels={"ty_le": "Tỷ lệ số đối tượng", "tich_luy": "Doanh thu tích lũy", "doi_tuong": ""})
    fig.update_xaxes(tickformat=".0%")
    fig.update_yaxes(tickformat=".0%")
    st.plotly_chart(style(fig, 280, legend=True), key="q2_pareto")

    # Voucher và giá trị đơn: so sánh ở mức ĐƠN HÀNG (đơn có ít nhất một dòng dùng voucher)
    st.markdown("##### Voucher ảnh hưởng thế nào tới giá trị đơn hàng?")
    o = num(q("""WITH o AS (SELECT order_id, bool_or(promotion_group_key > 0) AS co_voucher, sum(gross_amount) AS truoc_giam,
                                   sum(discount_amount) AS giam, sum(net_revenue) AS sau_giam, sum(quantity) AS so_mon
                            FROM dw.fact_order_item GROUP BY 1)
                 SELECT co_voucher, count(*) AS so_don, avg(truoc_giam) AS truoc_giam_tb, avg(giam) AS giam_tb,
                        avg(sau_giam) AS aov, avg(so_mon) AS mon_tb, sum(giam) / nullif(sum(truoc_giam), 0) AS ty_le_giam,
                        percentile_cont(0.5) WITHIN GROUP (ORDER BY sau_giam) AS trung_vi
                 FROM o GROUP BY 1"""))
    v = o[o.co_voucher].iloc[0] if o.co_voucher.any() else None
    nv = o[~o.co_voucher].iloc[0] if (~o.co_voucher).any() else None
    if v is None or nv is None:
        st.info("Chưa có đủ đơn có và không có voucher để so sánh.")
        return
    cols = st.columns(4)
    cols[0].metric("Tỷ lệ đơn dùng voucher", pct(v.so_don / (v.so_don + nv.so_don), 1), f"{intf(v.so_don)} đơn", delta_color="off", border=True)
    cols[1].metric("Giá trị đơn có voucher", vnd(v.aov), f"{pchg(chg(v.aov, nv.aov))} so với đơn không voucher", border=True)
    cols[2].metric("Giá trị đơn không voucher", vnd(nv.aov), border=True)
    cols[3].metric("Voucher giảm mỗi đơn", vnd(v.giam_tb), f"{pct(v.ty_le_giam, 1)} giá trị trước giảm", delta_color="off", border=True)

    left, right = st.columns([3, 2])
    with left:
        cmp = pd.DataFrame({"Chỉ số": ["Giá trị trước giảm", "Giá trị sau giảm (AOV)", "Trung vị sau giảm"],
                            "Có voucher": [v.truoc_giam_tb, v.aov, v.trung_vi], "Không voucher": [nv.truoc_giam_tb, nv.aov, nv.trung_vi]})
        melt = cmp.melt(id_vars="Chỉ số", var_name="Nhóm", value_name="vnd")
        fig = px.bar(melt, x="Chỉ số", y="vnd", color="Nhóm", barmode="group", text=melt.vnd.map(short),
                     color_discrete_map={"Có voucher": BLUE, "Không voucher": GREY}, labels={"vnd": "Đồng/đơn", "Chỉ số": ""})
        fig.update_traces(textposition="outside", cliponaxis=False)
        st.plotly_chart(style(fig, 320, legend=True), key="q2_voucher_cmp")
    promo = num(q("""SELECT p.promo_type AS loai_voucher, p.promo_code AS ma, p.min_order_value AS don_toi_thieu,
                            sum(m.order_count_na) AS so_don, sum(m.allocated_discount) AS giam_phan_bo,
                            sum(m.allocated_net_revenue) AS doanh_thu_phan_bo
                     FROM mart.mv_promotion_month m JOIN dw.dim_promotion p USING (promotion_key)
                     GROUP BY 1, 2, 3 ORDER BY 5 DESC"""))
    with right:
        block("Theo loại voucher", "Giảm giá đã phân bổ qua bridge (nhân trọng số).")
        if len(promo):
            bt = promo.groupby("loai_voucher", as_index=False).giam_phan_bo.sum()
            st.plotly_chart(hbar(bt, "giam_phan_bo", "loai_voucher", PURPLE, height=320), key="q2_voucher_type")
    tbl(promo, "q2_voucher", "Số đơn cộng theo tháng (đơn dùng một voucher qua hai tháng tính hai lần).")

    top10 = prod.head(10).doanh_thu.sum() / total
    level = "rất tập trung" if n50 / len(prod) <= 0.1 else "khá tập trung" if n50 / len(prod) <= 0.25 else "khá phân tán"
    lines = [f"Doanh thu {level}: chỉ **{n50}** sản phẩm ({dec(n50 / len(prod) * 100)}% số sản phẩm có bán) tạo ra 50% doanh thu, "
             f"**{n80}** sản phẩm tạo 80%; 10 sản phẩm lớn nhất chiếm {dec(top10 * 100)}%.",
             f"Sản phẩm đóng góp nhiều nhất là **{prod.san_pham.iloc[0][:60]}** ({short(prod.doanh_thu.iloc[0])}); "
             f"người bán đóng góp nhiều nhất là **{sell.cua_hang.iloc[0]}** ({short(sell.doanh_thu.iloc[0])}, hạng {sell.hang_hien_tai.iloc[0]}).",
             f"Đơn có voucher có giá trị bình quân **{vnd(v.aov)}**, {'cao' if v.aov >= nv.aov else 'thấp'} hơn đơn không voucher "
             f"**{dec(abs(chg(v.aov, nv.aov)) * 100)}%** ({vnd(nv.aov)}); voucher giảm bình quân {vnd(v.giam_tb)} mỗi đơn "
             f"({pct(v.ty_le_giam, 1)} giá trị trước giảm). Chỉ {pct(v.so_don / (v.so_don + nv.so_don), 1)} số đơn dùng voucher.",
             "Lưu ý: voucher có điều kiện giá trị đơn tối thiểu (100–200 nghìn đồng), nên đơn có voucher vốn đã lớn hơn. "
             "Chênh lệch là **tương quan**, chưa chứng minh voucher làm tăng giá trị đơn."]
    answer(lines)


# ------------------------------------------------------------------------------------------------
# Câu 3 — Bán chạy nhưng tồn thấp / tồn nhiều nhưng ít bán
# ------------------------------------------------------------------------------------------------
def q3():
    question(2)
    span = st.radio("Tính lượng bán trong", ["14 ngày gần nhất", "30 ngày gần nhất"], horizontal=True, key="q3_span")
    n = 14 if span.startswith("14") else 30
    df = num(q("""WITH k AS (SELECT max(date_key) AS mx FROM dw.fact_inventory_snapshot),
                       w AS (SELECT to_char(to_date(mx::text, 'YYYYMMDD') - %(n)s, 'YYYYMMDD')::int AS lo, mx FROM k),
                       s AS (SELECT p.product_id, sum(f.qty_sold) AS ban FROM dw.fact_inventory_snapshot f
                             JOIN dw.dim_product p USING (product_key), w WHERE f.date_key > w.lo AND f.date_key <= w.mx GROUP BY 1),
                       e AS (SELECT p.product_id, sum(f.quantity_on_hand) AS ton, sum(f.quantity_available) AS co_the_ban
                             FROM dw.fact_inventory_snapshot f JOIN dw.dim_product p USING (product_key), w
                             WHERE f.date_key = w.mx GROUP BY 1)
                  SELECT e.product_id, cur.product_name AS san_pham, r.category_name AS danh_muc, cur.list_price AS gia_ban,
                         coalesce(s.ban, 0) AS ban, e.ton, e.co_the_ban, (SELECT mx FROM k) AS den_ngay
                  FROM e LEFT JOIN s USING (product_id)
                  JOIN dw.dim_product cur ON cur.product_id = e.product_id AND cur.is_current
                  JOIN dw.dim_category c ON c.category_key = cur.category_key
                  JOIN dw.dim_category r ON r.category_key = c.root_category_key""", {"n": n}))
    if df.empty:
        st.info("Kho chưa có dữ liệu tồn kho.")
        return
    df["ban_ngay"] = df.ban / n
    df["so_ngay_du"] = (df.co_the_ban / df.ban_ngay).where(df.ban > 0)
    sold = df[df.ban > 0]
    hot_t = sold.ban.quantile(0.9) if len(sold) else 0
    low_t = df.ton.quantile(0.5)
    big_t = df.ton.quantile(0.8)
    df["nhom"] = "Bình thường"
    df.loc[(df.ban >= hot_t) & (df.ban > 0) & (df.ton <= low_t), "nhom"] = "Bán chạy, tồn thấp"
    df.loc[(df.ton >= big_t) & (df.ban == 0), "nhom"] = "Tồn nhiều, không bán"
    df.loc[(df.ton >= big_t) & (df.ban > 0) & (df.ban <= sold.ban.median()), "nhom"] = "Tồn nhiều, bán ít"
    den = pd.to_datetime(str(int(df.den_ngay.iloc[0])), format="%Y%m%d")
    st.caption(f"Tồn kho tại ngày {den:%d/%m/%Y}, cộng mọi kho; lượng bán là hàng xuất bán từ kho trong {n} ngày đến ngày này. "
               f"Ngưỡng: **bán chạy** = top 10% lượng bán của các sản phẩm có bán (≥ {hot_t:.0f} món); **tồn thấp** = nửa dưới về tồn (≤ {intf(low_t)} món); "
               f"**tồn nhiều** = top 20% về tồn (≥ {intf(big_t)} món); **bán ít** = có bán nhưng không quá trung vị lượng bán ({sold.ban.median():.0f} món).")

    cnt = df.nhom.value_counts()
    cols = st.columns(4)
    cols[0].metric("Sản phẩm đang kinh doanh", intf(len(df)), f"{intf(len(sold))} có bán trong {n} ngày", delta_color="off", border=True)
    cols[1].metric("Bán chạy, tồn thấp", intf(cnt.get("Bán chạy, tồn thấp", 0)), border=True)
    cols[2].metric("Tồn nhiều, bán ít", intf(cnt.get("Tồn nhiều, bán ít", 0)), border=True)
    cols[3].metric("Tồn nhiều, không bán", intf(cnt.get("Tồn nhiều, không bán", 0)), border=True)

    block("Lượng bán và tồn kho của từng sản phẩm", "Mỗi chấm là một sản phẩm; đường nét đứt là các ngưỡng phân loại.")
    colors = {"Bán chạy, tồn thấp": RED, "Tồn nhiều, bán ít": ORANGE, "Tồn nhiều, không bán": PURPLE, "Bình thường": "#cbd5e1"}
    fig = px.scatter(df.sort_values("nhom", key=lambda s: s == "Bình thường", ascending=False), x="ban", y="ton", color="nhom",
                     color_discrete_map=colors, hover_name="san_pham", hover_data={"danh_muc": True, "so_ngay_du": ":.0f", "nhom": False},
                     labels={"ban": f"Lượng bán {n} ngày (món)", "ton": "Tồn hiện có (món)", "nhom": "", "danh_muc": "Danh mục",
                             "so_ngay_du": "Số ngày đủ hàng"})
    fig.add_vline(x=hot_t, line_dash="dash", line_color=GREY)
    fig.add_hline(y=low_t, line_dash="dash", line_color=GREY)
    fig.add_hline(y=big_t, line_dash="dash", line_color=GREY)
    fig.update_traces(marker=dict(size=7, opacity=0.8))
    st.plotly_chart(style(fig, 420, legend=True), key=f"q3_scatter_{n}")

    cfg = {"san_pham": st.column_config.TextColumn("Sản phẩm", width="medium"), "danh_muc": "Danh mục",
           "ban": st.column_config.NumberColumn(f"Bán {n} ngày", format="%d"), "ton": st.column_config.NumberColumn("Tồn", format="%d"),
           "so_ngay_du": st.column_config.NumberColumn("Số ngày đủ hàng", format="%.0f")}
    hot = df[df.nhom == "Bán chạy, tồn thấp"].sort_values("so_ngay_du")[["san_pham", "ban", "ton", "so_ngay_du"]]
    slow = df[df.nhom.str.startswith("Tồn nhiều")].sort_values(["ban", "ton"], ascending=[True, False])[["san_pham", "ban", "ton", "so_ngay_du"]]
    left, right = st.columns(2)
    with left:
        block("Bán chạy nhưng tồn thấp — nên ưu tiên nhập thêm", "Xếp theo số ngày đủ hàng tăng dần.")
        st.dataframe(hot.head(15).assign(san_pham=lambda x: x.san_pham.str.slice(0, 40)), hide_index=True, column_config=cfg)
    with right:
        block("Tồn nhiều nhưng ít bán — đang giữ vốn", "Xếp theo lượng bán tăng dần, tồn giảm dần.")
        st.dataframe(slow.head(15).assign(san_pham=lambda x: x.san_pham.str.slice(0, 40)), hide_index=True, column_config=cfg)
    tbl(df[df.nhom != "Bình thường"][["product_id", "san_pham", "danh_muc", "nhom", "ban", "ton", "co_the_ban", "so_ngay_du"]],
          f"q3_phan_loai_{n}")

    lines = []
    if len(hot):
        h = hot.iloc[0]
        lines.append(f"Có **{len(hot)}** sản phẩm bán chạy nhưng tồn thấp. Cần chú ý nhất là **{h.san_pham[:60]}**: bán {h.ban:.0f} món trong {n} ngày, "
                     f"còn {intf(h.ton)} món, đủ bán khoảng {intf(h.so_ngay_du)} ngày.")
    if len(slow):
        lines.append(f"Có **{len(slow)}** sản phẩm tồn nhiều nhưng bán ít, trong đó **{cnt.get('Tồn nhiều, không bán', 0)}** sản phẩm "
                     f"không bán được món nào trong {n} ngày; đây là hàng đang giữ vốn.")
    med = df.so_ngay_du.median()
    lines.append(f"Trên dữ liệu mô phỏng, tồn kho rất lớn so với lượng bán (trung vị số ngày đủ hàng khoảng {intf(med)} ngày), "
                 "nên chưa có sản phẩm nào sắp hết hàng theo nghĩa tuyệt đối; phân loại trên là **tương đối** giữa các sản phẩm.")
    answer(lines)


# ------------------------------------------------------------------------------------------------
# Câu 4 — Chi phí quảng cáo so với doanh thu theo tháng × kênh (drill-across)
# ------------------------------------------------------------------------------------------------
def q4():
    question(3)
    d = num(q("""SELECT month_key, month_label AS thang, channel_name AS kenh, coalesce(net_revenue, 0) AS doanh_thu,
                        coalesce(campaign_net_revenue, 0) AS doanh_thu_chien_dich, coalesce(cost_amount, 0) AS chi_phi,
                        impressions AS hien_thi, clicks AS luot_click, missing_sales, missing_ads
                 FROM mart.v_drill_sales_ads ORDER BY month_key, channel_key"""))
    if d.empty:
        st.info("Kho chưa có dữ liệu.")
        return
    m = months()
    lab = dict(zip(m.month_key, m.nhan))
    d["thang"] = d.month_key.map(lab).fillna(d.thang)
    st.caption("Doanh thu (fact bán hàng) và chi phí quảng cáo (fact quảng cáo) được tổng hợp riêng rồi ghép theo **tháng × kênh** "
               "bằng FULL OUTER JOIN, nên vẫn giữ các kênh chỉ có một phía.")
    tm = d.groupby(["month_key", "thang"], as_index=False)[["doanh_thu", "chi_phi", "doanh_thu_chien_dich"]].sum()
    last = tm.iloc[-1]
    cols = st.columns(4)
    cols[0].metric(f"Chi phí quảng cáo {last.thang}", short(last.chi_phi), border=True)
    cols[1].metric("Chi phí / doanh thu", pct(last.chi_phi / last.doanh_thu if last.doanh_thu else None, 2), border=True)
    cols[2].metric("Doanh thu trên 1 đồng quảng cáo", f"{last.doanh_thu / last.chi_phi:,.0f} đ".replace(",", ".") if last.chi_phi else "—",
                   border=True)
    cols[3].metric("DT đơn chiến dịch / 1 đ QC", f"{last.doanh_thu_chien_dich / last.chi_phi:,.0f} đ".replace(",", ".")
                   if last.chi_phi else "—", border=True)

    left, right = st.columns(2)
    with left:
        block("Chi phí quảng cáo theo tháng và kênh")
        fig = px.bar(d, x="thang", y="chi_phi", color="kenh", barmode="group", text=d.chi_phi.map(lambda v: short(v) if v else "0"),
                     color_discrete_sequence=PALETTE, labels={"thang": "", "chi_phi": "Đồng", "kenh": "Kênh"})
        fig.update_traces(textposition="outside", cliponaxis=False)
        st.plotly_chart(style(fig, 320, legend=True), key="q4_cost")
    with right:
        block("Chi phí quảng cáo bằng bao nhiêu % doanh thu", "Không vẽ khi kênh chưa có doanh thu hoặc chưa có quảng cáo.")
        r = d[(d.doanh_thu > 0) & (d.chi_phi > 0)].assign(ty_le=lambda x: x.chi_phi / x.doanh_thu * 100)
        fig = px.bar(r, x="thang", y="ty_le", color="kenh", barmode="group", text=r.ty_le.map(lambda v: f"{v:.2f}%".replace(".", ",")),
                     color_discrete_sequence=PALETTE, labels={"thang": "", "ty_le": "% doanh thu", "kenh": "Kênh"})
        fig.update_traces(textposition="outside", cliponaxis=False)
        st.plotly_chart(style(fig, 320, legend=True), key="q4_ratio")

    show = d.assign(ty_le_cp=lambda x: (x.chi_phi / x.doanh_thu).where((x.doanh_thu > 0) & (x.chi_phi > 0)) * 100,
                    dt_tren_cp=lambda x: (x.doanh_thu / x.chi_phi).where(x.chi_phi > 0),
                    ctr=lambda x: (x.luot_click / x.hien_thi * 100).where(x.hien_thi > 0),
                    ghi_chu=lambda x: x.missing_sales.map({True: "Có quảng cáo, chưa có doanh thu", False: ""})
                    + x.missing_ads.map({True: "Có doanh thu, chưa có quảng cáo", False: ""}))
    show = show[["thang", "kenh", "doanh_thu", "doanh_thu_chien_dich", "chi_phi", "ty_le_cp", "dt_tren_cp", "hien_thi", "luot_click", "ctr", "ghi_chu"]]
    block("Bảng đối chiếu tháng × kênh")
    tbl(show, "q4_quang_cao_doanh_thu", cfg={
        "thang": "Tháng", "kenh": "Kênh", "doanh_thu": st.column_config.NumberColumn("Doanh thu (đ)", format="%d"),
        "doanh_thu_chien_dich": st.column_config.NumberColumn("DT đơn thuộc chiến dịch (đ)", format="%d"),
        "chi_phi": st.column_config.NumberColumn("Chi phí QC (đ)", format="%d"),
        "ty_le_cp": st.column_config.NumberColumn("Chi phí/DT", format="%.2f%%"),
        "dt_tren_cp": st.column_config.NumberColumn("DT trên 1 đ QC", format="%.0f"),
        "hien_thi": st.column_config.NumberColumn("Hiển thị", format="%d"), "luot_click": st.column_config.NumberColumn("Click", format="%d"),
        "ctr": st.column_config.NumberColumn("Tỷ lệ click", format="%.2f%%"), "ghi_chu": "Ghi chú"})

    lines = []
    for _, t in tm.iterrows():
        lines.append(f"**{t.thang}**: chi {short(t.chi_phi)} cho quảng cáo trên doanh thu {short(t.doanh_thu)}, "
                     f"tức chi phí bằng **{dec(t.chi_phi / t.doanh_thu * 100, 2)}%** doanh thu."
                     if t.doanh_thu else f"**{t.thang}**: chi {short(t.chi_phi)}, chưa có doanh thu.")
    for _, x in d[d.missing_ads & (d.doanh_thu > 0)].iterrows():
        lines.append(f"Kênh **{x.kenh}** ở {x.thang} có doanh thu {short(x.doanh_thu)} nhưng **chưa có chi phí quảng cáo**.")
    for _, x in d[d.missing_sales & (d.chi_phi > 0)].iterrows():
        lines.append(f"Kênh **{x.kenh}** ở {x.thang} đã chi {short(x.chi_phi)} quảng cáo nhưng **chưa có doanh thu** nào được ghi nhận.")
    lines.append("Chi phí quảng cáo rất nhỏ so với doanh thu, và doanh thu không chỉ đến từ quảng cáo, nên tỷ lệ này cho biết "
                 "**quy mô chi tiêu**, không phải hiệu quả nhân quả của quảng cáo.")
    answer(lines)


# ------------------------------------------------------------------------------------------------
# Câu 5 — Doanh thu theo hạng người bán và giá niêm yết TẠI THỜI ĐIỂM BÁN (SCD2)
# ------------------------------------------------------------------------------------------------
BANDS = [(0, 100e3, "< 100 nghìn"), (100e3, 200e3, "100–200 nghìn"), (200e3, 500e3, "200–500 nghìn"),
         (500e3, 1e6, "500 nghìn–1 triệu"), (1e6, 5e6, "1–5 triệu"), (5e6, float("inf"), "> 5 triệu")]


def band(v):
    for lo, hi, name in BANDS:
        if lo <= v < hi:
            return name
    return BANDS[-1][2]


def q5():
    question(4)
    st.caption("Hạng người bán và giá bán được tra theo **phiên bản SCD2 có hiệu lực tại ngày hoàn tất đơn**; "
               "giá niêm yết được chụp vào dòng hàng lúc bán. Cột 'hiện tại' dùng phiên bản mới nhất để so sánh.")
    t = num(q("""SELECT tier_at_sale, tier_current, sum(net_revenue) AS doanh_thu, sum(order_count_na) AS so_don
                 FROM mart.mv_sales_month_seller_tier GROUP BY 1, 2"""))
    at_sale = t.groupby("tier_at_sale").doanh_thu.sum()
    current = t.groupby("tier_current").doanh_thu.sum()
    tiers = [x for x in ["Mall", "Preferred", "Normal"] if x in set(at_sale.index) | set(current.index)]
    tb = pd.DataFrame({"Hạng": tiers, "Theo hạng lúc bán": [at_sale.get(x, 0) for x in tiers],
                       "Theo hạng hiện tại": [current.get(x, 0) for x in tiers]})
    tb["Chênh lệch"] = tb["Theo hạng hiện tại"] - tb["Theo hạng lúc bán"]
    moved = t[t.tier_at_sale != t.tier_current].doanh_thu.sum()

    st.markdown("##### a) Doanh thu theo hạng người bán")
    cols = st.columns(len(tiers) + 1)
    for i, x in enumerate(tiers):
        cols[i].metric(f"Hạng {x} (lúc bán)", short(at_sale.get(x, 0)), f"{pct(at_sale.get(x, 0) / at_sale.sum(), 1)} doanh thu",
                       delta_color="off", border=True)
    cols[-1].metric("Doanh thu bị gán sai nếu dùng hạng hiện tại", short(moved), border=True)
    left, right = st.columns([3, 2])
    with left:
        melt = tb.melt(id_vars="Hạng", value_vars=["Theo hạng lúc bán", "Theo hạng hiện tại"], var_name="Cách tính", value_name="dt")
        fig = px.bar(melt, x="Hạng", y="dt", color="Cách tính", barmode="group", text=melt.dt.map(short),
                     color_discrete_map={"Theo hạng lúc bán": BLUE, "Theo hạng hiện tại": GREY}, labels={"dt": "Đồng", "Hạng": ""})
        fig.update_traces(textposition="outside", cliponaxis=False)
        st.plotly_chart(style(fig, 320, legend=True), key="q5_tier")
    with right:
        st.dataframe(tb, hide_index=True, column_config={c: st.column_config.NumberColumn(c, format="%d") for c in tb.columns[1:]})
    ver = num(q("""SELECT s.seller_id, cur.shop_name AS cua_hang, s.tier AS hang, s.province_name AS tinh, nullif(s.valid_from, DATE '1900-01-01') AS tu_ngay,
                          nullif(s.valid_to, DATE '9999-12-31') AS den_ngay, count(f.order_id) AS so_dong,
                          coalesce(sum(f.net_revenue), 0) AS doanh_thu
                   FROM dw.dim_seller s JOIN dw.dim_seller cur ON cur.seller_id = s.seller_id AND cur.is_current
                   LEFT JOIN dw.fact_order_item f ON f.seller_key = s.seller_key
                   WHERE s.seller_id IN (SELECT seller_id FROM dw.dim_seller WHERE seller_id > 0 GROUP BY 1 HAVING count(DISTINCT tier) > 1)
                   GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY 1, 5 NULLS FIRST"""))
    block("Người bán đã đổi hạng: doanh thu ở từng phiên bản",
          "Mỗi dòng là một phiên bản SCD2; đơn hoàn tất trong khoảng hiệu lực nào thì tính cho hạng của phiên bản đó. "
          "Từ ngày trống = phiên bản đầu tiên; đến ngày trống = phiên bản hiện hành.")
    ver_show = ver.assign(tu_ngay=pd.to_datetime(ver.tu_ngay), den_ngay=pd.to_datetime(ver.den_ngay))
    tbl(ver_show, "q5_nguoi_ban_doi_hang", cfg={"tu_ngay": st.column_config.DateColumn("Từ ngày", format="DD/MM/YYYY"),
                                                "den_ngay": st.column_config.DateColumn("Đến ngày", format="DD/MM/YYYY")})

    st.markdown("##### b) Giá niêm yết và giá bán tại thời điểm bán")
    p = num(q("""SELECT f.list_price AS gia_niem_yet_luc_ban, f.unit_price AS gia_ban_luc_ban, cur.original_price AS gia_niem_yet_hien_tai,
                        cur.list_price AS gia_ban_hien_tai, f.quantity, f.list_amount, f.gross_amount, f.net_revenue, cur.product_id,
                        cur.product_name
                 FROM dw.fact_order_item f JOIN dw.dim_product v USING (product_key)
                 JOIN dw.dim_product cur ON cur.product_id = v.product_id AND cur.is_current"""))
    diff_list = int((p.gia_niem_yet_luc_ban != p.gia_niem_yet_hien_tai).sum())
    diff_sale = int((p.gia_ban_luc_ban != p.gia_ban_hien_tai).sum())
    cols = st.columns(4)
    cols[0].metric("Doanh thu theo giá niêm yết lúc bán", short(p.list_amount.sum()), border=True)
    cols[1].metric("Doanh thu theo giá bán lúc bán", short(p.gross_amount.sum()),
                   f"giảm {pct(1 - p.gross_amount.sum() / p.list_amount.sum(), 1)} so với niêm yết", delta_color="off", border=True)
    cols[2].metric("Doanh thu thuần (sau voucher)", short(p.net_revenue.sum()), border=True)
    cols[3].metric("Dòng có giá lúc bán khác hiện tại", intf(diff_list + diff_sale), f"trên {intf(len(p))} dòng", delta_color="off", border=True)

    p["khung_luc_ban"] = p.gia_niem_yet_luc_ban.map(band)
    p["khung_hien_tai"] = p.gia_niem_yet_hien_tai.map(band)
    bands = pd.DataFrame({"Khung giá niêm yết": [b[2] for b in BANDS]})
    bands["Theo giá lúc bán"] = bands["Khung giá niêm yết"].map(p.groupby("khung_luc_ban").net_revenue.sum()).fillna(0)
    bands["Theo giá hiện tại"] = bands["Khung giá niêm yết"].map(p.groupby("khung_hien_tai").net_revenue.sum()).fillna(0)
    bands["Số món"] = bands["Khung giá niêm yết"].map(p.groupby("khung_luc_ban").quantity.sum()).fillna(0)
    left, right = st.columns([3, 2])
    with left:
        block("Doanh thu thuần theo khung giá niêm yết")
        melt = bands.melt(id_vars="Khung giá niêm yết", value_vars=["Theo giá lúc bán", "Theo giá hiện tại"], var_name="Cách tính", value_name="dt")
        fig = px.bar(melt, x="Khung giá niêm yết", y="dt", color="Cách tính", barmode="group", text=melt.dt.map(lambda v: short(v) if v else ""),
                     color_discrete_map={"Theo giá lúc bán": BLUE, "Theo giá hiện tại": GREY}, labels={"dt": "Đồng", "Khung giá niêm yết": ""})
        fig.update_traces(textposition="outside", cliponaxis=False)
        st.plotly_chart(style(fig, 320, legend=True), key="q5_band")
    with right:
        st.dataframe(bands, hide_index=True, column_config={c: st.column_config.NumberColumn(c, format="%d") for c in bands.columns[1:]})

    top = (p.groupby(["product_id", "product_name"])
           .agg(niem_yet_luc_ban_min=("gia_niem_yet_luc_ban", "min"), niem_yet_luc_ban_max=("gia_niem_yet_luc_ban", "max"),
                ban_luc_ban_min=("gia_ban_luc_ban", "min"), ban_luc_ban_max=("gia_ban_luc_ban", "max"),
                niem_yet_hien_tai=("gia_niem_yet_hien_tai", "max"), ban_hien_tai=("gia_ban_hien_tai", "max"),
                so_mon=("quantity", "sum"), doanh_thu=("net_revenue", "sum"))
           .reset_index().sort_values("doanh_thu", ascending=False))
    block("Giá của các sản phẩm doanh thu cao nhất", "Giá lúc bán ghi dạng nhỏ nhất–lớn nhất nếu sản phẩm được bán ở nhiều mức giá.")
    tbl(top.head(30), "q5_gia_luc_ban")

    lines = ["Doanh thu theo hạng **lúc bán**: " + ", ".join(f"{x} {short(at_sale.get(x, 0))}" for x in tiers) + "."]
    if moved:
        lines.append(f"Nếu dùng hạng **hiện tại**, {short(moved)} doanh thu sẽ bị tính sai hạng, vì {ver.seller_id.nunique()} người bán "
                     "đã đổi hạng trong kỳ; SCD2 giữ đúng hạng tại thời điểm bán.")
        if len(ver):
            s = ver[ver.so_dong > 0].groupby("seller_id").filter(lambda x: len(x) > 1)
            if len(s):
                sid = s.seller_id.iloc[0]
                v = s[s.seller_id == sid]
                lines.append(f"Ví dụ người bán **#{sid}**: " + "; ".join(
                    f"hạng {r.hang} {'từ đầu' if pd.isna(r.tu_ngay) else f'từ {r.tu_ngay:%d/%m}'}: {int(r.so_dong)} dòng, {short(r.doanh_thu)}" for _, r in v.iterrows()) + ".")
    lines.append(f"Theo giá niêm yết lúc bán, doanh thu là {short(p.list_amount.sum())}; giá bán thực tế thấp hơn niêm yết "
                 f"{pct(1 - p.gross_amount.sum() / p.list_amount.sum(), 1)}, còn {short(p.gross_amount.sum())}.")
    if diff_list + diff_sale == 0:
        lines.append("Trong dữ liệu hiện có, **chưa có sản phẩm nào đổi giá**, nên giá lúc bán trùng giá hiện tại "
                     "(nguồn mô phỏng không có thao tác đổi giá). Cơ chế đã sẵn sàng: giá niêm yết được chụp trên từng dòng hàng, "
                     "giá bán tra theo phiên bản SCD2 của sản phẩm.")
    else:
        lines.append(f"Có {intf(diff_list + diff_sale)} dòng có giá lúc bán khác giá hiện tại; báo cáo dùng giá lúc bán.")
    answer(lines)


def render():
    st.caption("Mỗi tab trả lời một câu hỏi phân tích của đề tài. Khung **Trả lời** ở cuối mỗi tab được tính từ chính số liệu trong kho.")
    tabs = st.tabs(TABS)
    for tab, fn in zip(tabs, (q1, q2, q3, q4, q5)):
        with tab:
            fn()
