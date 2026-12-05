"""Work out the (start, end) of every part."""


def make_parts(duration: float, minutes: float):
    step = minutes * 60
    parts, t = [], 0.0
    while t < duration - 0.5:
        parts.append((t, min(t + step, duration)))
        t += step
    # a tiny leftover (< 2s) is merged into the previous part
    if len(parts) > 1 and parts[-1][1] - parts[-1][0] < 2:
        parts[-2] = (parts[-2][0], duration)
        parts.pop()
    return parts
