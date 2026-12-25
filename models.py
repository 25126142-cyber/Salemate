"""SaleMate — TUẦN 5–8: mua kèm và dự báo có đánh giá theo thời gian.

Chỉ nhận các dòng bán hàng hóa đã qua retail.load_dataset. Các hàm trả về
dict/list/số thông thường để lưu JSON; không lưu hoặc mở mô hình pickle.
"""

from collections import Counter, defaultdict
from hashlib import sha256
import math

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor


MODEL_VERSION = "salemate-models-1.0"
EVALUATION_CAP = 1500
MODEL_NAMES = ("naive", "mean4", "random_forest")
FEATURE_NAMES = ["lag_1", "lag_2", "lag_3", "lag_4", "mean_4", "std_4",
                 "week_sin", "week_cos"]
RF_PARAMS = dict(n_estimators=60, max_depth=5, min_samples_leaf=2,
                 random_state=42, n_jobs=1)


# ---------------------------------------------------------------------------
# TUẦN 5–6. FP-Growth, gợi ý giỏ hàng và kiểm tra trên các đơn về sau.
# ---------------------------------------------------------------------------
def _baskets(sales):
    """Một hóa đơn là một tập SKU. Dòng trùng không làm tăng số lần mua chung.

    Lấy thời điểm cuối hóa đơn: toàn bộ giỏ phải được biết trước khi đưa vào tập
    huấn luyện. Vì vậy một hóa đơn không bị chia sang nhiều tập dữ liệu.
    """
    if sales.empty:
        return []
    frame = sales[["InvoiceNo", "StockCode", "InvoiceDate"]].copy()
    frame["InvoiceNo"] = frame["InvoiceNo"].astype(str)
    frame["StockCode"] = frame["StockCode"].astype(str)
    frame["InvoiceDate"] = pd.to_datetime(frame["InvoiceDate"])
    grouped = frame.groupby("InvoiceNo", sort=False).agg(
        date=("InvoiceDate", "max"), items=("StockCode", lambda x: tuple(sorted(set(x)))))
    grouped = grouped.reset_index().sort_values(["date", "InvoiceNo"], kind="stable")
    return [{"invoice": str(r.InvoiceNo), "date": r.date, "items": r.items}
            for r in grouped.itertuples(index=False)]


def _names(sales):
    if sales.empty:
        return {}
    # Tên chỉ dùng hiển thị, không tham gia xếp hạng hay chọn mục tiêu kiểm tra.
    unique = sales[["StockCode", "Description"]].drop_duplicates("StockCode", keep="last")
    return {str(r.StockCode): str(r.Description) for r in unique.itertuples(index=False)}


def _fit_rules(baskets, max_products, min_support, min_pair_count):
    """Chạy FP-Growth thật trên ma trận hóa đơn × SKU, chỉ khai thác cặp.

    Các giỏ không có SKU trong top vẫn ở lại ma trận, nên mẫu số Support là
    toàn bộ hóa đơn của tập đang học, không chỉ các giỏ đã có sản phẩm top.
    """
    counts = Counter(sku for basket in baskets for sku in basket["items"])
    popular = sorted(counts, key=lambda sku: (-counts[sku], sku))
    n = len(baskets)
    threshold = max(float(min_support), min_pair_count / n) if n else 1.0
    columns = [sku for sku in popular[:max_products] if counts[sku] / n >= threshold]
    info = {"invoices": n, "products_mined": len(columns), "products_total": len(counts),
            "min_support": float(threshold), "min_pair_count": int(min_pair_count)}
    if n == 0 or len(columns) < 2 or threshold > 1:
        return [], popular, info
    from mlxtend.frequent_patterns import fpgrowth
    index = {sku: i for i, sku in enumerate(columns)}
    matrix = np.zeros((n, len(columns)), dtype=bool)
    for row, basket in enumerate(baskets):
        indexes = [index[sku] for sku in basket["items"] if sku in index]
        matrix[row, indexes] = True
    frequent = fpgrowth(pd.DataFrame(matrix, columns=columns), min_support=threshold,
                       use_colnames=True, max_len=2)
    rules = []
    for item in frequent.itertuples(index=False):
        if len(item.itemsets) != 2:
            continue
        a, b = sorted(item.itemsets)
        joint = int(round(float(item.support) * n))
        if joint < min_pair_count:
            continue
        for left, right in ((a, b), (b, a)):
            confidence = joint / counts[left]
            rules.append({"antecedent": left, "consequent": right,
                          "support": joint / n, "confidence": confidence,
                          "lift": confidence / (counts[right] / n),
                          "pair_count": joint, "antecedent_count": int(counts[left])})
    rules.sort(key=lambda r: (-r["confidence"], -r["lift"], -r["pair_count"],
                              r["antecedent"], r["consequent"]))
    return rules, popular, info


def _rule_index(rules):
    index = defaultdict(list)
    for rule in rules:
        index[rule["antecedent"]].append(rule)
    return index


def _suggest(cart_skus, model, index, k):
    cart = set(map(str, cart_skus))
    best = {}
    for source in sorted(cart):
        for rule in index.get(source, ()):
            sku = rule["consequent"]
            if sku in cart:
                continue
            score = (rule["confidence"] * min(rule["lift"], 5.0),
                     rule["confidence"], rule["pair_count"])
            if sku not in best or score > best[sku][0]:
                best[sku] = (score, rule)
    result = []
    for sku, (_, rule) in sorted(best.items(), key=lambda kv: (
            -kv[1][0][0], -kv[1][0][1], -kv[1][0][2], kv[0]))[:k]:
        source_name = model.get("names", {}).get(rule["antecedent"], rule["antecedent"])
        result.append({"sku": sku, "method": "association", "confidence": rule["confidence"],
                       "lift": rule["lift"], "pair_count": rule["pair_count"],
                       "antecedent": rule["antecedent"],
                       "reason": (f"{rule['confidence']:.1%} đơn có {source_name} cũng có "
                                  f"sản phẩm này; lift {rule['lift']:.2f}, "
                                  f"{rule['pair_count']} đơn mua chung.")})
    used = cart | {item["sku"] for item in result}
    for sku in model.get("popular", []):
        if len(result) >= k:
            break
        if sku not in used:
            result.append({"sku": sku, "method": "popularity", "confidence": None,
                           "lift": None, "pair_count": None, "antecedent": None,
                           "reason": "Phổ biến trong lịch sử; chưa có luật mua kèm phù hợp."})
            used.add(sku)
    return result


def recommend(cart_skus, model, k=4):
    """Gợi ý theo giỏ hiện tại, loại mọi sản phẩm đã có, dùng phổ biến dự phòng."""
    k = min(20, max(0, int(k)))
    return _suggest(cart_skus or [], model, _rule_index(model.get("rules", [])), k)


def _time_split(baskets):
    days = sorted({basket["date"].normalize() for basket in baskets})
    if len(days) < 7:
        return [], [], []
    train_stop = max(1, int(len(days) * 0.70))
    validation_stop = min(len(days) - 1, max(train_stop + 1, int(len(days) * 0.85)))
    train_end, validation_end = days[train_stop - 1], days[validation_stop - 1]
    train, validation, test = [], [], []
    for basket in baskets:
        day = basket["date"].normalize()
        (train if day <= train_end else validation if day <= validation_end else test).append(basket)
    return train, validation, test


def _cases(baskets):
    eligible = [basket for basket in baskets if len(basket["items"]) >= 2]
    result = []
    for basket in eligible[-EVALUATION_CAP:]:
        items = basket["items"]
        # Không dùng độ phổ biến hoặc tập SKU đã học để chọn mục tiêu dễ đoán.
        hidden = int(sha256(basket["invoice"].encode()).hexdigest()[:16], 16) % len(items)
        target = items[hidden]
        result.append(([sku for sku in items if sku != target], target))
    return result, len(eligible)


def _evaluate(cases, model, k=3):
    index = _rule_index(model["rules"])
    hit = popular_hit = covered = 0
    recommended_catalog = set()
    for context, target in cases:
        suggestions = _suggest(context, model, index, k)
        candidates = [item["sku"] for item in suggestions]
        hit += target in candidates
        covered += any(item["method"] == "association" for item in suggestions)
        recommended_catalog.update(candidates)
        cart = set(context)
        baseline = [sku for sku in model["popular"] if sku not in cart][:k]
        popular_hit += target in baseline
    n = len(cases)
    return {"n_eval": n, "hit_at_3": hit / n if n else None,
            "recall_at_3": hit / n if n else None,
            "popularity_hit_at_3": popular_hit / n if n else None,
            "popularity_recall_at_3": popular_hit / n if n else None,
            "rule_coverage": covered / n if n else None,
            "catalog_coverage": len(recommended_catalog) / len(model["popular"])
                if model["popular"] else None}


def build_recommender(sales, max_products=500, min_support=0.01, min_pair_count=10):
    """Chọn ngưỡng bằng validation, chấm test tương lai, sau đó refit để sử dụng.

    Hit@3 = Recall@3 vì mỗi giỏ chỉ ẩn một sản phẩm. Đây là thử nghiệm offline,
    không đo tỷ lệ chuyển đổi hay mức tăng doanh thu ngoài thực tế.
    """
    if not 0 < float(min_support) <= 1:
        raise ValueError("min_support phải lớn hơn 0 và không quá 1.")
    max_products, min_pair_count = int(max_products), int(min_pair_count)
    if not 2 <= max_products <= 1000 or min_pair_count < 1:
        raise ValueError("Số SKU khai thác từ 2–1000; số đơn mua chung tối thiểu từ 1.")
    baskets, names = _baskets(sales), _names(sales)
    train, validation, test = _time_split(baskets)
    threshold = {"confidence": 0.10, "lift": 1.05}
    limitations = [
        "Một giỏ chỉ ẩn một sản phẩm: Hit@3 và Recall@3 bằng nhau.",
        f"Chỉ khai thác cặp trong tối đa {max_products} SKU phổ biến; sản phẩm khác dùng dự phòng.",
        "Kết quả offline không chứng minh tăng doanh thu hoặc lợi nhuận.",
        "Không có thứ tự nhấp thực tế trong giỏ; việc ẩn sản phẩm là kịch bản đánh giá.",
    ]
    evaluation = {"status": "insufficient", "n_eval": 0, "hit_at_3": None,
                  "recall_at_3": None, "popularity_hit_at_3": None,
                  "popularity_recall_at_3": None, "rule_coverage": None,
                  "catalog_coverage": None, "validation_n": 0,
                  "validation_hit_at_3": None, "evaluation_cap": EVALUATION_CAP,
                  "train_invoices": len(train), "validation_invoices": len(validation),
                  "test_invoices": len(test), "limitations": list(limitations)}
    for group, prefix in ((train, "train"), (validation, "validation"), (test, "test")):
        evaluation[prefix + "_start"] = group[0]["date"].isoformat() if group else None
        evaluation[prefix + "_end"] = group[-1]["date"].isoformat() if group else None
    if train and validation and test:
        initial_rules, train_popular, train_info = _fit_rules(
            train, max_products, min_support, min_pair_count)
        validation_cases, n_validation = _cases(validation)
        test_cases, n_test = _cases(test)
        best_score, chosen_model, chosen_validation = None, None, None
        # Chỉ dùng validation để chọn ngưỡng; tuyệt đối không nhìn điểm test.
        for confidence in (0.10, 0.20, 0.30):
            for lift in (1.05, 1.20):
                rules = [rule for rule in initial_rules
                         if rule["confidence"] >= confidence and rule["lift"] >= lift]
                candidate = {"rules": rules, "popular": train_popular, "names": names}
                score = _evaluate(validation_cases, candidate)
                ranking = (score["hit_at_3"] or 0.0, score["rule_coverage"] or 0.0,
                           -confidence, -lift)
                if best_score is None or ranking > best_score:
                    best_score, chosen_model, chosen_validation = ranking, candidate, score
                    threshold = {"confidence": confidence, "lift": lift}
        evaluation.update(_evaluate(test_cases, chosen_model))
        evaluation.update({"status": "ready" if test_cases and validation_cases else "insufficient",
                           "validation_n": len(validation_cases),
                           "validation_hit_at_3": chosen_validation["hit_at_3"],
                           "validation_eligible": n_validation, "test_eligible": n_test,
                           "train_products_mined": train_info["products_mined"],
                           "test_new_target_cases": sum(target not in set(train_popular)
                                                        for _, target in test_cases),
                           "selected_thresholds": dict(threshold)})
        if len(test_cases) < 50:
            evaluation["limitations"].append("Ít hơn 50 giỏ kiểm tra; điểm đánh giá dễ dao động.")
    else:
        evaluation["limitations"].append("Cần ít nhất 7 ngày có dữ liệu để tách thời gian.")
    all_rules, popular, info = _fit_rules(baskets, max_products, min_support, min_pair_count)
    selected_rules = [rule for rule in all_rules if rule["confidence"] >= threshold["confidence"]
                      and rule["lift"] >= threshold["lift"]]
    return {"version": MODEL_VERSION, "algorithm": "FP-Growth (max_len=2)",
            "rules": selected_rules, "popular": popular, "names": names,
            "selected_thresholds": threshold, "training_info": info,
            "evaluation": evaluation, "limitations": limitations,
            "fit_scope": "Luật đang dùng được học lại trên toàn bộ lịch sử sau khi chấm test; "
                         "điểm test bên trên thuộc mô hình chỉ học dữ liệu train."}


# ---------------------------------------------------------------------------
# TUẦN 7–8. Dự báo lượng bán theo tuần; so baseline và kiểm tra tương lai.
# ---------------------------------------------------------------------------
def _weekly(sales, sku):
    if sales.empty:
        return pd.Series(dtype=float), {"complete_weeks": 0}
    dates = pd.to_datetime(sales["InvoiceDate"])
    mask = sales["StockCode"].astype(str).eq(str(sku))
    if not mask.any():
        return pd.Series(dtype=float), {"complete_weeks": 0}
    first_day, last_day = dates.loc[mask].min().normalize(), dates.max().normalize()
    # Bỏ tuần đầu nếu dữ liệu của SKU bắt đầu giữa tuần; không điền 0 trước khi xuất hiện.
    first_monday = first_day + pd.Timedelta(days=(7 - first_day.weekday()) % 7)
    last_sunday = last_day - pd.Timedelta(days=(last_day.weekday() + 1) % 7)
    last_monday = last_sunday - pd.Timedelta(days=6)
    metadata = {"data_cutoff": dates.max().isoformat(),
                "excluded_partial_start": first_day.weekday() != 0,
                "excluded_partial_end": last_day > last_sunday,
                "last_complete_week": last_monday.strftime("%Y-%m-%d"),
                "first_complete_week": first_monday.strftime("%Y-%m-%d"),
                "target_may_be_partly_observed": last_monday + pd.Timedelta(days=7) <= last_day}
    if first_monday > last_monday:
        metadata["complete_weeks"] = 0
        return pd.Series(dtype=float), metadata
    week_start = dates.loc[mask].dt.to_period("W-SUN").dt.start_time
    values = pd.Series(sales.loc[mask, "Quantity"].to_numpy(dtype=float), index=week_start)
    grouped = values.groupby(level=0).sum()
    weekly = grouped.reindex(pd.date_range(first_monday, last_monday, freq="W-MON"), fill_value=0.0)
    metadata["complete_weeks"] = len(weekly)
    return weekly.astype(float), metadata


def _features(history, target_week):
    tail = np.asarray(history[-4:], dtype=float)
    week = int(pd.Timestamp(target_week).isocalendar().week)
    return [float(tail[-1]), float(tail[-2]), float(tail[-3]), float(tail[-4]),
            float(tail.mean()), float(tail.std(ddof=0)),
            math.sin(2 * math.pi * week / 52.1775), math.cos(2 * math.pi * week / 52.1775)]


def _fit_forecast(values, weeks, stop):
    """Fit chỉ với nhãn ở vị trí < stop. Giá trị tuần stop chưa được nhìn thấy."""
    train_x = [_features(values[:i], weeks[i]) for i in range(4, stop)]
    model = RandomForestRegressor(**RF_PARAMS)
    model.fit(np.asarray(train_x), np.asarray(values[4:stop]))
    return model


def _walk_forward(values, weeks, origins, use_forest):
    predictions = []
    for stop in origins:
        history = values[:stop]
        row = {"week": weeks[stop].strftime("%Y-%m-%d"), "actual": float(values[stop]),
               "naive": float(history[-1]), "mean4": float(np.mean(history[-4:])),
               "random_forest": None}
        if use_forest:
            forest = _fit_forecast(values, weeks, stop)
            prediction = forest.predict([_features(history, weeks[stop])])[0]
            row["random_forest"] = max(0.0, float(prediction))
        predictions.append(row)
    return predictions


def _errors(predictions):
    result = {}
    for model in MODEL_NAMES:
        valid = [row for row in predictions if row.get(model) is not None]
        if not valid:
            result[model] = {"mae": None, "wape": None}
            continue
        actual = np.asarray([row["actual"] for row in valid], dtype=float)
        prediction = np.asarray([row[model] for row in valid], dtype=float)
        error = np.abs(actual - prediction)
        denominator = float(np.abs(actual).sum())
        result[model] = {"mae": float(error.mean()),
                         "wape": float(error.sum()) / denominator if denominator else None}
    return result


def forecast_product(sales, sku):
    """Dự báo một tuần kế tiếp từ tuần đầy đủ cuối cùng.

    >=32 tuần: 6 tuần validation, 6 tuần test, tối thiểu 20 tuần ban đầu.
    Chọn mô hình bằng MAE validation. Trong test, giữ tên mô hình đã chọn,
    huấn luyện mở rộng chỉ với dữ liệu đã biết trước từng tuần dự báo.
    """
    sku = str(sku)
    weekly, metadata = _weekly(sales, sku)
    selected_rows = sales.loc[sales["StockCode"].astype(str).eq(sku)]
    name = str(selected_rows["Description"].iloc[-1]) if len(selected_rows) else sku
    warnings = [
        "Dự báo lượng bán quan sát được; chưa có tồn kho để ước tính nhu cầu bị mất hoặc lượng cần nhập.",
        "Các tuần không bán sau lần xuất hiện đầu được điền 0; chưa biết do hết hàng hay không có khách.",
        "Tầm dự báo là một tuần; sai số lịch sử không bảo đảm độ chính xác ở tương lai.",
    ]
    result = {"version": MODEL_VERSION, "status": "insufficient", "sku": sku, "name": name,
              "history": [{"week": week.strftime("%Y-%m-%d"), "qty": float(qty)}
                          for week, qty in weekly.items()],
              "future": None, "selected_model": None,
              "metrics": {"validation": _errors([]), "test": _errors([])},
              "predictions_test": [], "feature_importance": {}, "model_params": dict(RF_PARAMS),
              "metadata": metadata, "warnings": warnings}
    metadata.update({"train_weeks": 0, "validation_weeks": 0, "test_weeks": 0,
                     "train_end": None, "validation_start": None, "validation_end": None,
                     "test_start": None, "test_end": None})
    n = len(weekly)
    if n < 4:
        warnings.append("Chưa có 4 tuần đầy đủ để tính trung bình 4 tuần.")
        return result
    values, weeks = weekly.to_numpy(), list(weekly.index)
    next_week = weeks[-1] + pd.Timedelta(days=7)
    if n < 32:
        predictions = _walk_forward(values, weeks, range(max(4, n - 6), n), False)
        selected = "mean4"
        result["status"] = "baseline_only"
        warnings.append("Chưa đủ 32 tuần đầy đủ: chỉ dùng baseline trung bình 4 tuần, chưa huấn luyện RF.")
        metadata["train_weeks"] = n - len(predictions)
        metadata["test_weeks"] = len(predictions)
        metadata["train_end"] = weeks[n - len(predictions) - 1].strftime("%Y-%m-%d")
        future_value = float(np.mean(values[-4:]))
    else:
        val_start, test_start = n - 12, n - 6
        validation_predictions = _walk_forward(values, weeks, range(val_start, test_start), True)
        validation_metrics = _errors(validation_predictions)
        # Nếu bằng điểm, ưu tiên baseline đơn giản hơn.
        selected = min(("mean4", "naive", "random_forest"),
                       key=lambda model: validation_metrics[model]["mae"])
        predictions = _walk_forward(values, weeks, range(test_start, n), True)
        forest = _fit_forecast(values, weeks, n)
        future_predictions = {"naive": float(values[-1]), "mean4": float(np.mean(values[-4:])),
                              "random_forest": max(0.0, float(forest.predict(
                                  [_features(values, next_week)])[0]))}
        future_value = future_predictions[selected]
        result["future_candidates"] = future_predictions
        result["metrics"]["validation"] = validation_metrics
        result["predictions_validation"] = validation_predictions
        result["feature_importance"] = {
            feature: float(value) for feature, value in zip(FEATURE_NAMES, forest.feature_importances_)}
        result["status"] = "ready"
        metadata.update({"train_weeks": val_start, "validation_weeks": 6, "test_weeks": 6,
                         "train_end": weeks[val_start - 1].strftime("%Y-%m-%d"),
                         "validation_start": weeks[val_start].strftime("%Y-%m-%d"),
                         "validation_end": weeks[test_start - 1].strftime("%Y-%m-%d")})
        warnings.append("Chọn mô hình bằng validation; giữ lựa chọn khi chấm 6 tuần test. "
                        "Số tuần test còn nhỏ, nên cần đánh giá thêm khi có dữ liệu mới.")
        warnings.append("Độ quan trọng đặc trưng thuộc RF học lại trên lịch sử, không chứng minh nguyên nhân bán tăng/giảm.")
    result["selected_model"] = selected
    result["future"] = {"week": next_week.strftime("%Y-%m-%d"),
                         "quantity": max(0.0, future_value), "model": selected}
    for row in predictions:
        row["selected"] = row[selected]
    result["predictions_test"] = predictions
    result["metrics"]["test"] = _errors(predictions)
    if predictions:
        metadata["test_start"], metadata["test_end"] = predictions[0]["week"], predictions[-1]["week"]
    if metadata.get("target_may_be_partly_observed"):
        warnings.append("Tuần đích đang có dữ liệu một phần trong nguồn; phần đó được bỏ khỏi huấn luyện.")
    positive = values[values > 0]
    if len(positive) and float(values.max()) > 8 * float(np.median(positive)):
        warnings.append("Có tuần lượng bán rất lớn so với trung vị; cần rà đơn sỉ/bất thường trước khi dùng kế hoạch.")
    return result


def make_model_report(sales, skus=None):
    """Báo cáo gọn cho trình bày. Mặc định chọn 3 SKU bằng phần lịch sử đầu."""
    if skus is None:
        dates = pd.to_datetime(sales["InvoiceDate"])
        days = sorted(dates.dt.normalize().unique())
        cutoff = days[max(0, int(len(days) * 0.70) - 1)] if days else None
        early = sales.loc[dates.dt.normalize() <= cutoff] if cutoff is not None else sales
        top = early.groupby("StockCode")["LineRevenue"].sum().sort_values(ascending=False)
        skus = top.head(3).index.astype(str).tolist()
    return {"version": MODEL_VERSION, "recommender": build_recommender(sales),
            "forecasts": [forecast_product(sales, sku) for sku in skus]}


def run_self_tests():
    """Kiểm tra bài toán nhỏ có đáp án tính tay và ranh giới thời gian."""
    import json
    checks = {}
    def row(invoice, date, sku, qty=1):
        return {"InvoiceNo": invoice, "InvoiceDate": pd.Timestamp(date), "StockCode": sku,
                "Description": sku, "Quantity": qty, "UnitPrice": 2.0, "LineRevenue": qty * 2.0}
    records = []
    for invoice, items in (("1", ["A", "B"]), ("2", ["A", "B"]),
                           ("3", ["A"]), ("4", ["C"])):
        records.extend(row(invoice, "2011-01-03", sku) for sku in items)
    records.append(row("1", "2011-01-03", "A"))  # Dòng trùng không nhân đôi mua chung.
    frame = pd.DataFrame(records)
    rules, popular, info = _fit_rules(_baskets(frame), 20, 0.1, 1)
    rule = next(r for r in rules if r["antecedent"] == "A" and r["consequent"] == "B")
    checks["pair_support_confidence_lift"] = (
        math.isclose(rule["support"], 0.5) and math.isclose(rule["confidence"], 2 / 3)
        and math.isclose(rule["lift"], 4 / 3) and rule["pair_count"] == 2)
    model = {"rules": rules, "popular": popular, "names": {}}
    checks["all_cart_items_excluded"] = not ({"A", "B"} &
        {r["sku"] for r in recommend(["A", "B"], model, 3)})
    checks["cold_start_fallback"] = recommend(["UNKNOWN"], model, 1)[0]["method"] == "popularity"
    dates = pd.date_range("2011-01-03", periods=36, freq="W-MON")
    weekly_rows = [row(str(i), date, "SKU", 10 + i % 4) for i, date in enumerate(dates)]
    # Mốc toàn bộ nguồn vào Chủ nhật để tuần cuối đầy đủ.
    weekly_rows.append(row("end", dates[-1] + pd.Timedelta(days=6), "OTHER", 1))
    f = pd.DataFrame(weekly_rows)
    weekly, metadata = _weekly(f, "SKU")
    values, weeks = weekly.to_numpy(), list(weekly.index)
    before = _walk_forward(values, weeks, [30], True)[0]
    changed = values.copy(); changed[31:] = 99999
    after = _walk_forward(changed, weeks, [30], True)[0]
    checks["future_values_cannot_change_earlier_prediction"] = before == after
    result = forecast_product(f, "SKU")
    checks["validation_then_test"] = (result["status"] == "ready"
        and result["metadata"]["validation_end"] < result["metadata"]["test_start"]
        and len(result["predictions_test"]) == 6)
    partial = f.loc[~f.InvoiceNo.eq("end")].copy()
    checks["partial_last_week_excluded"] = len(_weekly(partial, "SKU")[0]) == 35
    short = f.loc[f.InvoiceDate < dates[10]].copy()
    checks["short_history_baseline_only"] = forecast_product(short, "SKU")["status"] == "baseline_only"
    checks["unknown_sku_insufficient"] = forecast_product(f, "MISSING")["status"] == "insufficient"
    json.dumps(result, allow_nan=False)
    checks["json_finite"] = True
    return {"passed": all(checks.values()), "checks": checks}
