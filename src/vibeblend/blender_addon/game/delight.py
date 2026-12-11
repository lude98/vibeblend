"""Light removal for AI-mesh colour (numpy only, no Blender).

An AI generator bakes its lighting into the colour: lum ~ albedo * ao ** k. Within one chromaticity (one material
hue) the albedo is constant, so log lum depends on log ao only through the light. The fit pools the per-bin slopes
of log lum over log ao; a dark material that only happens to sit in recesses has its own hue bin and a small AO
spread there, so it does not pass for light."""
import numpy as np

LIGHT_R = 0.5      # pooled correlation of log lum with log ao that counts as baked-in light
K_MIN = 0.1        # and its slope
K_MAX = 1.5        # slope clip (a stronger light is not undone fully)
AO_MIN = 0.05      # texels with less AO stay as they are (no division by ~0)
CHROMA_BINS = 12   # chromaticity bins per axis
BIN_MIN = 50       # texels a bin needs
AO_SPREAD = 0.1    # p90 - p10 of AO a bin needs
GAIN_MAX = 4.0     # largest brightening


def _lum(rgb):
    return rgb @ np.array([0.2126, 0.7152, 0.0722])


def fit(rgb, ao, mask):
    """(k, r, n): slope and correlation of log luminance over log AO, pooled over chromaticity bins; n texels used."""
    lum = _lum(rgb)
    use = mask & (ao >= AO_MIN) & (lum > 1e-3)
    if not use.any():
        return 0.0, 0.0, 0
    c, a, y = rgb[use], ao[use], np.log(lum[use])
    s = np.maximum(c.sum(axis=1), 1e-9)
    ix = np.clip((c[:, 0] / s * CHROMA_BINS).astype(int), 0, CHROMA_BINS - 1)
    iy = np.clip((c[:, 1] / s * CHROMA_BINS).astype(int), 0, CHROMA_BINS - 1)
    bins = ix * CHROMA_BINS + iy
    x = np.log(a)
    sxy = sxx = syy = 0.0
    n = 0
    for b in np.unique(bins):
        sel = bins == b
        if sel.sum() < BIN_MIN:
            continue
        p10, p90 = np.percentile(a[sel], (10, 90))
        if p90 - p10 < AO_SPREAD:
            continue
        xb, yb = x[sel] - x[sel].mean(), y[sel] - y[sel].mean()
        sxy, sxx, syy, n = sxy + float((xb * yb).sum()), sxx + float((xb * xb).sum()), \
            syy + float((yb * yb).sum()), n + int(sel.sum())
    if not n or sxx <= 0.0 or syy <= 0.0:
        return 0.0, 0.0, 0
    return float(np.clip(sxy / sxx, 0.0, K_MAX)), float(sxy / np.sqrt(sxx * syy)), n


def decide(param, k, r):
    """Strength 0..1 for a delight parameter: None off, 'auto' on when the fit shows light, a number clipped."""
    if param is None:
        return 0.0
    if param == "auto":
        return 1.0 if r >= LIGHT_R and k >= K_MIN else 0.0
    return float(np.clip(float(param), 0.0, 1.0))


def strength(param, k, r):
    """decide(), but a fit without a slope (k < K_MIN) removes nothing, whatever the parameter says."""
    return decide(param, k, r) if k >= K_MIN else 0.0


def remove(rgb, ao, mask, k, strength):
    """rgb with the light divided out inside mask where ao >= AO_MIN; everything else unchanged."""
    use = mask & (ao >= AO_MIN)
    gain = np.clip(np.where(use, ao, 1.0) ** (-k * strength), 1.0, GAIN_MAX)
    out = rgb.copy()
    out[use] = np.clip(rgb[use] * gain[use][:, None], 0.0, 1.0)
    return out
