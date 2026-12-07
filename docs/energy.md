# As implemented

Per track, on the mono 22050 Hz signal:

| Feature | Definition |
|---|---|
| `lufs` | `pyloudnorm.Meter(sr).integrated_loudness(x)` — ITU-R BS.1770-4 |
| `spectral_flux` | `mean_t( max(0, mean_f( log1p(abs(X_t)) − log1p(abs(X_{t−1})) ) ) )`, STFT `n_fft=2048, hop=512`, magnitude |
| `onset_density` | `len(librosa.onset.onset_detect(onset_envelope=..., units='time')) / duration_s` |
| `pulse_clarity` | max of `autocorr(onset_envelope)` normalised to `[0,1]`, over lags within ±5 % of one beat period |
| `hf_ratio` | `sum(abs(X)² for f ≥ 4000 Hz) / sum(abs(X)² all f)`, same STFT, averaged over frames |

All five are `measured`. Then, against `library_stats` over all tracks with all five features:

```text
z_i = (x_i - μ_i) / max(σ_i, 1e-6)
E_raw = 0.30*z_lufs + 0.25*z_spectral_flux + 0.20*z_pulse_clarity
      + 0.15*z_onset_density + 0.10*z_hf_ratio
p = (#{E_raw_j <= E_raw} ) / n
energy = clamp(round(1 + 9*p), 1, 10)
```

Constants live in `ENERGY_WEIGHTS` in `djset/analyze/energy.py` and are part of `params`, so changing them invalidates the cache automatically. `energy` is `inferred`. If `n < 10`, write no `energy` attribute, emit `energy-insufficient-library`, and still write the five raw features.

`energy_profile` = the same five features computed on each section's samples (structure present) or on 30-second windows (absent), z-scored **within the track**, mapped to 1–10 by `1 + 9*percentile`, output as `[{"start": f, "end": f, "energy": int}]`.
