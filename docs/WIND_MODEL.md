# Building-aware diagnostic wind model

Every new real FV run uses one production pipeline: a parameterized mean lee-side building wake, mass-consistency projection, and bounded strain-based scalar mixing. There is no product mode switch. The Python solver version is 0.2.0. Older immutable runs retain their original model version and artifacts.

## Scientific scope

The method predicts a steady three-dimensional mean velocity field, including a parameterized lee-side reversal and recovering velocity deficit. It does not solve momentum, resolve time-dependent turbulent eddies, or establish field accuracy in Nguyen Hue. The moving streamlets visualize calculated mean vectors, not pollutant particles or resolved turbulence.

The design follows the fast diagnostic approach described by [Bernard et al., URock 2023a](https://doi.org/10.5194/gmd-16-5703-2023) and the [QES-Winds theory](https://qes-documentation.readthedocs.io/en/v2.1.0/QES-Winds.html). The implementation is independent and partial, not the complete URock or QES software. No third-party solver implementation is bundled.

## Building influence and mass balance

The arrays use [z,y,x] order. Ground-contiguous solid columns with equal roof height form four-connected blocks. A stepped roof can form several voxel blocks, so their count differs from the input building-record count.

For the horizontal inlet direction, transform each block footprint to along-wind and cross-wind coordinates. Intersect wind-parallel rays with actual voxel rectangles to find the downwind facade, including open gaps in irregular footprints. Effective along-wind length L, cross-wind width W and height H determine cavity length using URock Appendix A4:

`Lc = 1.8 W / ((L/H)^0.3 (1 + 0.24 L/H))`.

A lateral/vertical ellipsoid determines local cavity length l. For downstream distance d with 0 < d/l < 1, initialize along-wind velocity as `-a U(H) (1-d/l)^2`. The frozen strength a is 0.75. This negative-velocity form follows Appendix B3. The lateral radius W/2 is a documented narrow-footprint adaptation, rather than URock's complete stacked-facade geometry.

From q=d/l equal to 1 to f=3, recover positive velocity with factor `1-q^(-1.5)[1-(q-1)/(f-1)]^2`. The positive finite-length recovery is an explicit adaptation. It does not reproduce the ambiguous printed negative sign in URock B4. Overlapping influence zones select the strongest signed deficit without adding velocities. Full rooftop, upstream, vegetation and street-canyon parameterizations are not implemented.

Apply the existing mass-consistency projection after initialization. Its corrected staggered face velocities drive transport. Cell vectors and browser exports are reconstructed from those same faces. Impermeable solid faces remain zero. Calm inlet invents no wake, and blocks less than two layers tall or with a cavity shorter than two horizontal cell widths are reported as unresolved and skipped. Unsupported floating solids and nonparallel inlet directions fail explicitly.

## Scalar mixing and conservative transport

Added scalar diffusivity uses the algebraic Smagorinsky form on the steady mean field: `Kt=(Cs Delta)^2 |S|/Sc_t`, with `Delta=(dx dy dz)^(1/3)` and `|S|=sqrt(2 sum(Sij^2))`. Constants are Cs=0.17 and Sc_t=0.7, capped at 10 m²/s. The form is described in [WES 2018, section 2.4.1](https://wes.copernicus.org/articles/3/589/2018/). Applying it here is a practical scalar closure, not an LES calculation or a calibrated local turbulence model.

Air-only finite differences avoid treating solid zeros as fluid gradients. Add Kt to background directional diffusivities. Adjacent cells share one arithmetic face coefficient, so exchange cancels in the mass ledger. Both face and sparse implementations use the same coefficients. The explicit stability limit bounds the combined outgoing advection and diffusion rates. Wall and outer diffusive fluxes remain zero. Bounds, positivity, divergence and mass gates must pass before the API publishes a run.

## Validation and parameter selection

Four strengths (0.25, 0.5, 0.75, 1.0) were compared on development stations of AIJ Case A. The criterion minimized vector RMSE while improving wake streamwise error without worsening outside-wake vector error. Strength 0.75 was frozen before testing the different Case B building. Previously inspected A/H data are supporting checks, not independent confirmation. No parameters were retuned on Case B or its refined mesh.

| AIJ Case B normalized vector RMSE | Projection-only reference | Building-aware model |
| --- | ---: | ---: |
| All 224 points, original mesh | 0.562187 | 0.386086 |
| 60 wake points, original mesh | 0.683123 | 0.160129 |
| 164 outside-wake points, original mesh | 0.510838 | 0.440700 |
| All 224 points, refined along-wind mesh | 0.565139 | 0.386409 |
| 60 wake points, refined mesh | 0.683859 | 0.160327 |
| 164 outside-wake points, refined mesh | 0.514910 | 0.441060 |

The original Case B mesh is 120×100×100 at 0.01×0.01×0.005 m. The refined mesh is 240×100×100 at 0.005×0.01×0.005 m, with unchanged bounds. All observations remain comparable. The refined check tests sensitivity in the building-depth direction, not a complete three-direction grid-convergence study. Published coordinates are millimetres, converted to metres. Raw lateral velocity is reversed to the curator's positive-y convention.

On the previously inspected Case A held-out stations, vector RMSE decreases from 1.650697 to 1.203442 m/s. Outside-wake vector RMSE decreases from 1.402899 to 1.335823 m/s, while its streamwise component increases from 1.211872 to 1.245757 m/s (2.8%). This regression is retained explicitly.

Case H uses a passive tracer and identical 808 valid observations, dt=0.00025 s and 12,000 steps. Held-out wake normalized concentration RMSE decreases from 16.289859 to 12.600271, outside-wake RMSE from 2.817760 to 1.190293 with wake plus mixing. Strength 1.0 performs better on the Case H wake alone and worse outside; no configuration is claimed best on every metric. Tracer agreement does not validate local PM2.5 concentrations.

The benchmark-only projection baseline can be reproduced independently of the single product pipeline:

```powershell
python -m scripts.benchmark-aij-case-a <case-a-data> <new-output>
python -m scripts.benchmark-aij-case-a <case-a-data> <new-output> --wake
python -m scripts.benchmark-aij-case-b <case-b-data> <new-output>
python -m scripts.benchmark-aij-case-b <case-b-data> <new-output> --refine-depth
python -m scripts.benchmark-aij-case-h <case-h-data> <new-output> --dt 0.00025
python -m scripts.benchmark-aij-case-h <case-h-data> <new-output> --wake --strain-mixing --dt 0.00025
```

Benchmark scripts verify published data checksums. Complete measured and predicted values, settings, exclusions and errors are preserved with each output. Use a new output directory each time. Benchmark flags select scientific comparisons, not website modes.

## Web and provenance

The normal Run action creates a full configuration snapshot. The real Python process calculates the field, exports NetCDF/CSV/manifest and wind vectors, and NestJS verifies artifact hashes before transactional import. Settings and model identity are recorded in `metrics.json` and `wind.nc`. Published runs are immutable. New results must be generated, not created by relabeling old concentrations.

Wind vectors are sampled every two horizontal cells (10 m on the standard grid), instead of every five cells, to retain smaller lee zones. The frontend interpolates those solved vectors and does not add random curls. Display interpolation is an approximation and is not the full solver field. The standard 500,000-cell domain is still used for concentration analysis.

## Data attribution and limitations

- [AIJ Case A](https://zenodo.org/records/15050148), [Case B](https://zenodo.org/records/15401456) and [Case H](https://zenodo.org/records/15429872): CC BY 4.0. Retain dataset creators and record metadata with redistributed measurements.
- [Case B frame and sign convention](https://aij.eddy3d.com/cases/case-b/data/).
- URock article and its equations: CC BY 4.0. Independently implemented adaptations are identified above. No URock/UMEP or QES GPL implementation was copied.

Empirical influence-zone overlap, stepped-roof simplification, unresolved small cavities, assumed scalar-mixing constants, coarse urban geometry, boundary-domain sensitivity and lack of local measured validation remain limitations. Changing to RANS/LES would require a separate inlet/roughness/wall/mesh/convergence validation, not just a package installation. This model is suitable for comparative scenario exploration under stated assumptions, without claiming field-measured or universally optimal predictions.
