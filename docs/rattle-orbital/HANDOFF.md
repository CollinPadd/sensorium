# Rattle orbital proof — handoff

State as of 2026-12-21. Written so the next session can start work instead of
re-deriving what this one found. Nothing here has been checked by the Rattle
compiler; the whole point of the open questions below is that they are the
things that will break first.

## What exists

| File | State |
|---|---|
| `src/lib.rt` | 5 functions with contracts. Unchecked. |
| `specs/Lib.antt` | Real-valued model in ℝ. Unchecked, and its imports are guesses — see Q1. |
| `orbital_vectors.json` | Reference values both implementations must reproduce. Generated, trustworthy. |
| `BUILD.bazel` | **Missing.** Two lines, see below. |
| `proofs/Invariants.antt` | **Missing.** Can be empty — no loops yet. |
| `proofs/Lib.antt` | **Missing.** This is the actual work. |

```python
# BUILD.bazel, in full
load("//bazel:rules.bzl", "rattle_library")
rattle_library(name = "orbital")
```

## Verified facts, read out of anthropics/rattle @ main

Do not re-litigate these; they cost a lot of fetches.

- **Rattle has a full verified libm.** `library/core/src/num/elementary/` —
  `trig.rt` symlinks to `third_party/llvm-libc/`, `arc.rt` to
  `third_party/core-math/`. Also exp, log, power, roots, tanh, plus `nearest/`
  (correctly rounded), `faithful/` (1 ulp), `narrow/`, `lanes/` (SIMD), `tables/`.
- **`f64::sin`, `cos`, `sin_cos`, `tan`, `asin`, `acos`, `atan`, `atan2` all
  exist**, each with two clauses:
  ```rust
  ensures near { specs.elementary.Near64 (specs.elementary.acos self) result }
  ensures same { specs.f64.forget_nan_bits result ≡ specs.arc_model.acos self }
  ```
  A real-valued reference (`specs.elementary.*`) and a bit-exact model
  (`specs.arc_model.*`). Use the first.
- **`acos` has no `requires`.** Out-of-domain input is permitted and returns
  NaN. So `InAcosDomain` is not discharged by acos's precondition — it is what
  *you* must establish in order to prove your own `NotNan` clause. The contract
  in `lib.rt` is shaped correctly but its comment overstates the mechanism.
- Rounding relations live in `core/specs/Numbers/Elementary.antt`:
  `Near64`, `Nearest64 = Gives (Rounds binary64)`, `AlmostNearest64`.
- The reference reals are AnTT's classical ℝ, sources at `antt/lib/reals/src/`
  (`Analysis/Trig.antt`, `Field/`, `Dedekind/`, `Rational/`, `Theorems.antt`).
- The float contract example to copy is `rattle/tests/programs/quadratic/roots`
  — `src/lib.rt`, `specs/Lib.antt`, `proofs/NoNan.antt`, `BUILD.bazel`.
- Calibration: **not-NaN for one quadratic root is ~180 lines of AnTT**,
  importing from eight `RattleSep.Proofs.Ieee.*` modules.

## Open questions — resolve these before writing proofs

**Q1. Import paths in `specs/Lib.antt` are invented.** `RattleReals.Analysis.Trig`,
`RattleReals.Real`, `RattleReals.Order` were pattern-matched from the quadratic
example's `RattleIeee.*` / `RattleIntegers.*`, not read. The sources are under
`antt/lib/reals/src/`; find how they are actually exposed. **Highest priority —
nothing elaborates until this is right.**

**Q2. Is there a π constant?** `lib.rt` writes `specs::PI` and no such thing was
verified. Check `core/src/num/constants.rt`.

**Q3. What is the NotNan predicate for a bare `Float`?** The quadratic example
defines `HasNoNan : Option Float → Type 0` for its own use. `lib.rt` writes
`specs.f64.NotNan`, which appears in the library's own contracts but was not
confirmed importable from a user crate.

**Q4. `real` and `negate` in `specs/Lib.antt` are assumed.** The coercion from
`Float` to `ℝ`, and real negation. Names unverified.

**Q5. Do real literals work?** `re = 6378.137` as an `ℝ` may need to be built
from a rational, the way the quadratic spec builds floats with
`fin false 1 (pos 1)` rather than writing `2.0`.

## Numerical results — already established, do not redo

Falsification runs, before any proof attempt:

| Claim | Result |
|---|---|
| `InAcosDomain` given `r > RE`, `0 ≤ eps < π/2` | **Holds.** 400,006 cases incl. r within 1 ulp of RE, eps within 1 ulp of π/2. Max argument 0.99999999999999889. |
| `escapes_from_tether` ≡ `r³ ≥ 2μ/ω²` | **Holds.** 0 disagreements over 200,088 radii, incl. 81 within ulps of the 53,123.525 km threshold. |
| `central_angle` is strictly positive | **FALSE in binary64.** 654 of 400,006 return exactly +0.0; none negative. True in ℝ. Contract weakened to `IsNonNegative` and the reason recorded in both files. |

That last row is the method worth keeping: **falsify before proving.** Thirty
seconds of random search found a false theorem that would have cost days of
confusing AnTT.

## Environment — the real blocker

From `rattle/README.md`, verbatim: *"x86-64 Linux with AVX2, 16 GiB of memory,
about 10 GB of disk, network access, gcc, and Bazelisk installed as `bazel`.
Build the compiler from source, which takes four to six hours and also needs
rustup and 32 GiB of memory."*

The machine here is Windows 11. WSL2 works at 64 GB host RAM; otherwise a cloud
VM for the bootstrap, then 16 GiB to run. First proof build after that is
~5 minutes on 12 cores. The four-hour bootstrap is because the compiler is
written in Rattle and self-hosts until two O3 builds match byte for byte.

## Order of work

1. Get a Linux box and bootstrap. Everything else is blocked on this.
2. `rattle build --unproved` on `lib.rt` — fastest way to find syntax errors
   without touching proofs.
3. Resolve Q1–Q5 by elaborating `specs/Lib.antt` alone.
4. Prove `orbital_speed` first. One divide, one sqrt, a real `Near64` contract.
   Smallest function that exercises the whole pipeline — if it goes green the
   imports and spec names are right.
5. Then `central_angle`'s `in_domain` and `not_nan`. This is the theorem worth
   having and the one worth putting in a portfolio.
6. `escapes_from_tether` last — proving a float comparison agrees with an
   algebraic condition *at the boundary* is the nastiest ulp reasoning here,
   even though the search says it is true.

Two habits from `skills/rattle/SKILL.md` that save days: look for an existing
lemma before proving one (`references/lemmas.md` indexes lists, bits, floats),
and when `grind_qf` or `omega` prints values that break a goal, read them —
real values mean a bug or a weak invariant, impossible ones mean a missing fact.
