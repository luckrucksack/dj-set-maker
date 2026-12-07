| Attribute | Allowed provenance | Source format | Never |
|---|---|---|---|
| `duration_s`, `sample_rate`, `channels`, `format` | `measured` | `probe:1.0.0` | — |
| `bpm`, `bpm_raw` | `measured` | `tempo:1.0.0` | `inferred` |
| `beat_grid` | `measured` | `tempo:1.0.0` | — |
| `chords` | `measured` | `chords:1.0.0` | — |
| `key`, `camelot`, `key_confidence` | `measured` if a key model produced it; `inferred` if derived from chords/chroma | `key:1.0.0:skey` / `key:1.0.0:chord_profile` | `lookup` unless it came from a tag |
| `key_from_tag` | `lookup` | `tag:mutagen` | — |
| `primary_progression` | `inferred` | `key:1.0.0` | `measured` |
| `chord_pace` | `inferred` | `chords:1.0.0` | `measured` |
| `sections` | `measured` | `structure:1.0.0` | — |
| `cues` | `inferred` | `cues:1.0.0` | `measured` |
| `lufs`, `spectral_flux`, `pulse_clarity`, `onset_density`, `hf_ratio` | `measured` | `energy:1.0.0` | — |
| `energy`, `energy_profile` | `inferred` | `energy:1.0.0` | `measured` |

Two rules the store enforces, not the caller:
1. `provenance` is a closed enum; anything else is a `CHECK` violation and raises `InvalidProvenance`.
2. If `provenance == "inferred"`, `source` must **not** contain `skey`, `beat_this`, `chordia` or `allin1` — those are measurement models. Violation raises `ProvenanceMismatch`.
