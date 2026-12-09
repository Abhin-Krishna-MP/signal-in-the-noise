import numpy as np

HORIZON = 20
LOOKBACK = 20


def sigmoid(value):
    return 1 / (1 + np.exp(-np.clip(value, -30, 30)))


def dataset(stock, market):
    stock = np.log(stock)
    market = np.log(market)
    relative = stock - market
    rows = []
    for end in range(LOOKBACK, len(stock)):
        rows.append([relative[end] - relative[end - 5],
                     relative[end] - relative[end - LOOKBACK],
                     np.std(np.diff(stock[end - LOOKBACK:end + 1]))])
    outcomes = (relative[LOOKBACK + HORIZON:] > relative[LOOKBACK:-HORIZON]).astype(float)
    return np.array(rows), outcomes


def predict(features, labels, row):
    if len(labels) < 40:
        raise ValueError("At least 40 completed training examples are required")
    center = features.mean(axis=0)
    scale = np.maximum(features.std(axis=0), 1e-8)
    design = np.column_stack((np.ones(len(labels)), (features - center) / scale))
    coefficients = np.zeros(design.shape[1])
    for _ in range(100):
        residual = sigmoid(design @ coefficients) - labels
        penalty = 0.05 * coefficients
        penalty[0] = 0
        coefficients -= 0.15 * (design.T @ residual / len(labels) + penalty)
    return float(sigmoid(coefficients @ np.r_[1, (row - center) / scale]))


def estimate(stock, market):
    rows, labels = dataset(stock, market)
    return predict(rows[:len(labels)], labels, rows[-1])


def backtest(stock, market):
    rows, labels = dataset(stock, market)
    errors = []
    for index in range(40 + HORIZON - 1, len(labels), HORIZON):
        training_end = index - HORIZON + 1
        probability = predict(rows[:training_end], labels[:training_end], rows[index])
        errors.append((probability - float(labels[index])) ** 2)
    return errors
