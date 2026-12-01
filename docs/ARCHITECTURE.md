# Kiến trúc hệ thống

## Kiến trúc triển khai

![Kiến trúc ứng dụng GIS 3D](img/architecture-monolith-vi.svg)

Sơ đồ này dùng chung với báo cáo. NestJS phục vụ Web GIS React và REST API, quản lý hàng đợi trong PostgreSQL và giám sát tiến trình tính toán Python. PostgreSQL/PostGIS lưu cảnh và kết quả có thể truy vấn, còn bộ tệp giữ trường khoa học, cấu hình và mã băm để đối chiếu.

| Thành phần | Trách nhiệm và cách phối hợp |
| --- | --- |
| Web GIS React | Tổ chức bản đồ, lựa chọn độ cao, mô phỏng, phân tích và xuất dữ liệu. Facade phối hợp yêu cầu và cập nhật bản đồ qua một đầu mối. Observer thông báo thay đổi trạng thái để bản đồ và bảng điều khiển cùng phản ánh lựa chọn hiện tại. |
| API và nghiệp vụ NestJS | DTO kiểm đầu vào, controller tiếp nhận HTTP, service kiểm điều kiện nghiệp vụ, model thực hiện SQL tham số hóa và giao dịch. Schema giữ hợp đồng dữ liệu. |
| Điều phối và bộ thích nghi Python | Nhận một tác vụ qua giao dịch có khóa, sau đó chạy Python ngoài giao dịch. Adapter chuyển cấu hình, tiến độ và trạng thái kết thúc sang hợp đồng chung để phần điều phối không phụ thuộc trực tiếp vào cách đọc stdout. |
| Kiểm tra và công bố | Kiểm manifest, mã băm và bộ đầu ra rồi nhập các bảng con cùng trạng thái thành công trong một giao dịch. DB kiểm đủ cột XY, bộ chỉ số, phép kiểm đạt và metadata tệp bắt buộc trước khi công bố. |
| PostgreSQL/PostGIS | Lưu hàng đợi, hình học EPSG:32648, lưới, mảng nồng độ và thông tin truy vết. Khóa ngoại ghép bảo vệ liên hệ giữa cột nồng độ và ô lưới. |
| Kho tệp | Lưu NetCDF, CSV, cấu hình, manifest và nhật ký. Tệp nằm ngoài giao dịch DB nên phải kiểm toàn vẹn và sao lưu đồng bộ với DB. |

Migration `0005_result_contract.sql` siết dữ liệu nồng độ hữu hạn, không âm, biên lưới và điều kiện công bố. Cột `study_area_id` trong `concentration_columns` là khóa vật lý suy ra từ lần chạy, được trigger kiểm và dùng cho FK `(study_area_id,i,j)` tới `grid_cells`. Đây là dư thừa có kiểm soát để DB bảo vệ tham chiếu, không phải tuyên bố toàn bộ schema vật lý đạt 3NF. Xem [thiết kế DB](DATABASE.md).

Migration `0006_scene_history_and_coverage.sql` khóa cảnh đã có lần chạy, kịch bản đã được sử dụng và danh mục ngưỡng. Khóa tư vấn theo giao dịch tại đầu câu lệnh tuần tự hóa ghi cảnh với tạo lần chạy đầu tiên. Các luồng ghi khoa học yêu cầu READ COMMITTED. Độ phủ `complete` mặc định yêu cầu đủ mẫu khí, `partial` phải khai báo riêng trước công bố, còn ô công trình luôn NULL. Metadata run đã công bố cũng bất biến, tránh hạ trạng thái để sửa dữ liệu con. Kết nối API có timeout SQL và chờ khóa ở phía PostgreSQL, hoàn tác trước khi tái sử dụng, đồng thời trả 503 an toàn khi hết ngân sách. Đây là bảo vệ cho thao tác SQL thông thường, không chống quản trị viên tắt trigger.

Các biểu tượng trong sơ đồ thuộc Bootstrap Icons. Thông báo giấy phép được giữ tại [LICENSE](../frontend/public/vendor/bootstrap-icons/LICENSE).

> Tài liệu này được dẫn xuất từ [`spec.md`](spec.md) và [`RESEARCH.md`](RESEARCH.md).
> Spec quy định *điều gì phải đúng*; tài liệu này mô tả *các thành phần ghép với nhau như thế
> nào và phương án nào bị loại*. Nếu có mâu thuẫn, spec là chuẩn yêu cầu.
>
> Kế hoạch triển khai nằm trong [`ROADMAP.md`](ROADMAP.md); tài liệu này không lặp lại lịch
> theo tuần và phân công nhân sự.

## 1 · Thành phần

**Cập nhật 28/10/2026:** sơ đồ tổng quan dưới đây mô tả monolith hiện có; mục luồng phân tích/xuất kết quả ghi nhận A9.2–A9.4 đã triển khai. Đối chiếu yêu cầu giảng viên và trạng thái qua
spec §4–6, không suy ra tính năng đã có từ một node trên sơ đồ.

Sơ đồ triển khai phía trên là hình kiến trúc dùng chung với báo cáo và README.

Sơ đồ tổng quan nhóm theo người dùng, ứng dụng NestJS, lưu trữ và nguồn ngoài.
Python nằm trong ranh giới ứng dụng dưới dạng tiến trình con; PostgreSQL/PostGIS
chạy riêng trong Docker, không phải một microservice nghiệp vụ. Bản Mermaid dưới
đây bổ sung luồng tính toán bên trong solver.

```mermaid
flowchart TB
    subgraph USERS["Người dùng"]
        WEB["Web GIS 3D<br/>MapLibre + deck.gl"]
    end

    subgraph APP["NestJS modular monolith — một ứng dụng triển khai"]
        API["DTO validation → Controllers"]
        DOMAIN["Study areas, scenarios, simulation and results services"]
        MODEL["Feature models and transactions"]
        EXEC["Internal simulation executor<br/>spawn Python CLI · one run at a time"]
        STATIC["Serve React build and compatibility viewer"]
        API --> DOMAIN
        DOMAIN --> MODEL
        EXEC --> MODEL
        STATIC --> WEB
        subgraph PY["Python solver subprocess"]
            VOX["GIS preparation + voxelisation"]
            WIND["corrected face wind · Poisson CG / SOR"]
            TR["FV advection–diffusion"]
            GAU["Gaussian baseline"]
            AN["verification · analysis · export"]
            VOX --> WIND
            VOX --> GAU
            WIND --> TR
            VOX --> TR
            TR --> AN
            GAU --> AN
        end
    end

    PG["PostgreSQL + PostGIS<br/>geometry · runs · metrics · slices"]
    ART["Local artifact directory<br/>NetCDF · CSV.gz · JSON · logs · manifest"]

    WEB -->|"same-origin HTTP/JSON"| API
    MODEL -->|"SQL/PostGIS"| PG
    EXEC -->|"child process + run_id/config path"| PY
    PY -->|"exit code · metrics · manifest"| EXEC
    PY --> ART
    ART -->|"verified files"| EXEC
    API --> ART
```

**Các field trong mỗi run dùng chung lưới.** Mask nhà, nhân tử Lagrange, nồng độ và bản
`u,v,w` tại tâm ô cho phân tích có thứ tự `[z,y,x]`, baseline 100 × 100 × 50.
Face field lệch nửa ô có shape `uf=[z,y,x+1]`, `vf=[z,y+1,x]`, `wf=[z+1,y,x]`;
transport dùng trực tiếp các flux mặt đã correction, không nội suy lại từ tâm (BR-36).
Giữ lưới chung giảm chuyển đổi giữa các bước solver nhưng không loại trừ lỗi alignment:
GIS đầu vào, NetCDF→DB và projected CRS→web vẫn cần kiểm. Nghiên cứu khác lưới là run
riêng, không phải cặp comparison A8 tương thích.

Kiến trúc của bản demo hiện tại là **modular monolith**. NestJS là một ứng dụng duy
nhất chứa các module nghiệp vụ, phục vụ frontend và gọi pipeline Python bằng tiến trình con.
PostgreSQL/PostGIS là cơ sở dữ liệu của monolith; NetCDF là định dạng artifact khoa học. Python
được giữ riêng về ngôn ngữ để tái sử dụng solver NumPy/SciPy, nhưng không có API, queue hay vòng
đời deployment riêng.

Trong mỗi NestJS feature, dependency đi một chiều:
`controller → service → model → DatabaseService`. DTO chỉ validate input; `schemas/` giữ
domain/response contract; adapter file/solver/manifest nằm trong `services/`. Controller và
service không chứa SQL, còn model không ném HTTP exception.

Phân tích tuần 8 nằm trong `SimulationResultsModule`, không thêm service triển
khai độc lập: `SpatialAnalysisController → SpatialAnalysisService →
SpatialAnalysisModel → DatabaseService`. DTO comparison/region validate
input, `schemas/spatial-analysis.schema.ts` giữ kiểu dữ liệu; model dùng SQL
tham số hóa và index GiST/PK hiện có, không cần migration hay bảng tensor mới.
Service kiểm pair/mask trước khi trả ΔC, kiểm polygon và tổng hợp mean theo thể
tích khí. `frontend/legacy/viewer-analysis.js` giữ trạng thái/lỗi/race của UI và overlay trong
cùng MapLibre/deck.gl; `viewer-api.js` nhận JSON hoặc CSV. Gió/profile hiện hữu
vẫn thuộc run gốc. Không đổi pipeline Python, phương trình hoặc dữ liệu nguồn.

## 2 · Luồng dữ liệu

Các stage số trị vẫn giao tiếp bằng **file trên đĩa/artifact**, không truyền tensor lớn qua
HTTP hay giữ toàn bộ pipeline trong RAM của NestJS. `SimulationModule` đọc file gốc được trỏ bởi
`PROJECT_CONFIG_PATH`, tạo `run_id`, lưu config snapshot bất biến theo run, spawn Python CLI với
snapshot đó và đọc manifest khi tiến trình kết thúc. PostgreSQL là nguồn
sự thật về trạng thái; không có message broker hoặc worker service.

| # | Stage | Reads | Writes |
| --- | --- | --- | --- |
| 0 | GIS preparation + voxelisation | footprints, heights, roads, water/green, grid | `scene package`, `H (y,x)`, `B (z,y,x)` |
| 0b | Emissions | road network, emission factors | `S (z,y,x)` |
| B | Gaussian baseline | the voxel field | `C_gaussian (z,y,x)` |
| 1 | Wind | `B`, meteorology | cell-centred `u,v,w` để phân tích + corrected face velocities `uf,vf,wf` cho transport |
| 2 | Transport | `uf,vf,wf`, `S`, `B` | `C (z,y,x)`, mass ledger, positivity metrics |
| 3 | Analysis and export | `C` | figures, statistics, web payload |
| 4 | Python subprocess completion | outputs + manifest + exit code | executor kiểm checksum/gate rồi import `columns.csv.gz` theo batch trong transaction |
| 5 | `SimulationResultsModule` | run metadata, PostGIS columns, artifact refs | slice/exceedance/profile/summary/volume DTO + artifact download |
| 6 | Web 3D | API responses + versioned scene package | data-derived LoD1 city, concentration/wind layers, profiles, status dashboard |

### Vòng đời một run (user flow)

```mermaid
sequenceDiagram
    actor U as Người dùng (web)
    participant API as NestJS API
    participant DB as PostgreSQL/PostGIS
    participant EX as Internal executor
    participant PY as Python solver (child process)

    U->>API: POST /api/runs {scenario_id, model}
    API->>API: validate DTO (sai → 400, không tạo run)
    API->>API: đọc PROJECT_CONFIG_PATH + tạo snapshot theo run_id
    API->>DB: INSERT simulation_runs status=queued + config_snapshot
    API-->>U: 202 {run_id}
    EX->>DB: lấy run queued cũ nhất (concurrency = 1; advisory lock theo transaction, đếm running rồi claim)
    EX->>DB: status=running (attempt giữ nguyên: 1 khi tạo, +1 mỗi lần retry)
    EX->>PY: spawn [-m src.solver run --run-id … --config … --out …]
    loop mỗi dòng stdout
        PY-->>EX: {"event":"progress", …}
        EX->>DB: cập nhật progress
    end
    U->>API: GET /api/runs/:id (poll)
    API-->>U: status, progress
    alt exit 0, manifest hợp lệ, checksum khớp, verification pass
        EX->>DB: import batch columns.csv.gz → concentration_columns, metrics, checks, artifacts
        EX->>DB: status=succeeded
        U->>API: GET /api/runs/:id/slices?z_m=1.5
        API->>DB: query (DATABASE.md §3)
        API-->>U: GeoJSON + units + threshold + model_version
    else exit 2 / 3 / 4, timeout, hoặc manifest sai
        EX->>DB: status=failed, error_kind, error_message, lưu solver.log
        U->>API: GET /api/runs/:id
        API-->>U: failed + lý do (không phải HTTP 500)
        U->>API: POST /api/runs/:id/retry
        API->>DB: status=queued (giữ run_id, attempt tăng, không nhân đôi kết quả)
    end
    Note over EX,DB: Monolith khởi động lại: run còn running → stale, cho phép retry có kiểm soát (BR-21)
```

**Why files rather than a pipeline object.** Each stage re-runs alone. The wind field is the
slowest thing to get right, and being able to re-run transport fifty times against one frozen
wind field — without recomputing geometry — is the difference between a solver you can debug and
one you cannot.

## 3 · Ranh giới và nguồn sự thật

Hệ thống chỉ có **một application boundary**: NestJS modular monolith. Bên trong có module web,
API, simulation orchestration, results và persistence; Python là child process nội bộ chứ không
là service. Prototype web tĩnh được giữ để tái sử dụng renderer, nhưng bản cuối dùng same-origin
API của monolith và không đọc trực tiếp file nội bộ.

### Mô hình dữ liệu không gian và ánh xạ lưu trữ

Đây là hệ kết hợp **vector GIS + 3D Array/voxel + quan hệ/artifact**. Nhà nguồn dùng footprint và height để đùn LoD1; trường C(z,y,x) là trường thể tích 3D riêng. Không gán toàn bộ hệ là 2.5D chỉ vì nhà có mái phẳng, và không gọi mesh cửa sổ là mô hình dữ liệu B-rep đã được quản lý topology.

| Dạng đối tượng | Biểu diễn trong ứng dụng | Lưu/tra ở đâu | Phân tích và giới hạn |
|---|---|---|---|
| Điểm | Vị trí chọn, tâm ô, vị trí mẫu trên tuyến | i/j/k và tọa độ tính từ grid; trả qua API | Điểm truy vấn là dữ liệu dẫn xuất, không có bảng điểm quan trắc giả |
| Đường | Đường giao thông; tuyến mặt cắt WGS84 | roads trong PostGIS; tuyến truy vấn trong request | Chiếu sang CRS mét trước đo/đặt mẫu; tuyến không phải đường đi của hạt gió |
| Mặt | Footprint, mặt nước/cây xanh, vùng chọn | geometry XY trong PostGIS và scene package | Giao/bao phủ/diện tích bằng PostGIS; không coi các phép XY tự tính được khối 3D bất kỳ |
| Khối nhà | Footprint + height và mask voxel B | buildings, grid_cells.solid_from_k/solid_to_k; B trong NetCDF | Cột rắn LoD1 liên tục; không biểu diễn hầm hoặc mái đua bằng một khoảng k |
| Thể tích không khí | Các voxel có C, solid/no-data phân biệt | NetCDF đầy đủ; concentration_columns.real[] theo z | Giao thể tích = diện tích giao XY × overlap z; C=0 hợp lệ, null không biến thành 0 |
| Thời gian và provenance | Trạng thái run, thời gian vật lý, tham số, ID/hash/version | simulation_runs/metrics/artifacts và manifest | Hiện viewer xem kết quả cuối từng run; animation gió không phải chuỗi C(t) đã lưu |

Một voxel là [x0+i·dx,x0+(i+1)·dx) × [y0+j·dy,y0+(j+1)·dy) × [k·dz,(k+1)·dz), tâm cộng nửa bước. Sáu ô kề qua mặt tạo adjacency ngầm cho FV; mặt chung dùng cùng flux. PG array k+1 ánh xạ về Python/JS k. Ví dụ fixture 2×2×4 dùng để giải thích và kiểm solid, zero, no-data, biên ô và giao một phần trước khi trình bày cảnh 500.000 voxel.

Ví dụ đã có trong fixture PostGIS 2×2×4: origin=(686000,1191300) m, dx=dy=5 m, dz=2 m, CRS EPSG:32648; k bắt đầu từ 0.

| k | Khoảng z / tâm (m) | C tại cột (0,0) | C tại cột (1,0), µg/m³ |
|---:|---|---|---:|
| 0 | [0,2) / 1 | NULL — solid | 10 |
| 1 | [2,4) / 3 | NULL — solid | 5 |
| 2 | [4,6) / 5 | NULL — solid | 3 |
| 3 | [6,8) / 7 | 2 — air | 1 |

Ô (i=1,j=0,k=1) có tâm (686007,5;1191302,5;3) m, offset mảng phẳng 5 và đọc PG `c_ug_m3[2]`. Độ cao yêu cầu 2 m thuộc chính tầng này. Với vùng fixture giao 10 m² của cột (1,0) và dải [1,3), hai tầng mỗi tầng giao dày 1 m: V=20 m³, mean=(10×10+5×10)/20=7,5 µg/m³. Cột (0,0) bị loại theo solid mask, không biến NULL thành không khí sạch. Đây là ví dụ tính tay/test tham chiếu, không phải nồng độ quan trắc hoặc số production.

Báo cáo/slide A4 cần dẫn từ mô hình khái niệm (đối tượng/quan hệ) sang mô hình logic (ERD/keys/arrays) rồi mô hình vật lý (PostGIS/index/NetCDF), kèm truy vấn và kết quả cụ thể. Ma trận G1.1…G3.1 và tiêu chí trình bày ở ROADMAP §2; không thêm service hay đổi DB để có tên công nghệ.

| Boundary | Source of truth | How the copies stay honest |
| --- | --- | --- |
| Grid geometry | file `PROJECT_CONFIG_PATH`, mặc định `config/project.yaml` | Mỗi run lưu snapshot bất biến trước khi queued; solver chỉ đọc snapshot đó. Nothing else defines domain or spacing |
| Array order | the grid model's documented convention | `[z, y, x]` for 3D, `[y, x]` for 2D, asserted by a unit test |
| On-disk field contract | the netCDF writer | Writer ghi tọa độ/units, `positive="up"` trên z và nhãn CF; AC-3 vẫn cần mở bằng QGIS/Panoply và kiểm metadata, không suy đạt chuẩn từ nhãn Conventions |
| Solver stability | the CFL helper | The time step is **computed from the velocity field**, never passed in as a constant, and the realised Courant number is reported back |
| Web payload | API DTO + OpenAPI của monolith | Viewer lấy study area, scene, scenario, run và volume từ `/api`. Script nghiên cứu có thể sinh lại bản xuất tĩnh khi cần. |
| Run state | `simulation_runs` trong PostgreSQL | monolith restart quét lại `queued/running`, đánh dấu run gián đoạn và cho phép chạy lại có kiểm soát |
| Spatial geometry | PostGIS với SRID + GiST | mọi phép đo dùng projected CRS; migration/ingest reject geometry sai |
| Full 3D tensor | NetCDF artifact + checksum | NetCDF là bản khoa học gốc; DB giữ bản dẫn xuất `concentration_columns` (`real[]` theo z) để query/profile/web, được import lại idempotent từ artifact đã kiểm checksum |
| Internal Python contract | CLI arguments + versioned manifest schema | không có network contract; NestJS kiểm exit code, checksum và schema |
| 3D city scene | versioned scene package derived from GIS sources | building IDs, footprints, `height_m`, roads, water/green and CRS match the voxel input; no hand-placed buildings |

Ngoại hình viewer nằm tại `frontend/src/lib/buildingAppearance.ts`: palette ngà/pearl, kính minh họa,
material và preset ambient + key/fill cho deck.gl 9.4.0. Chi tiết mặt đứng rõ dần theo
zoom; không tải ảnh texture, không đưa cửa sổ/vật liệu/ánh sáng vào DB hay solver.
Đây là cấu hình trực quan, không phải mô phỏng mặt trời. Nguồn tham khảo ở RESEARCH §9.
| Scientific release gate | verification record attached to `run_id` | API chỉ công bố run khi face-divergence, CFL, positivity, wall flux, mass balance và artifact checksum đều pass |
| Thresholds and units | versioned project configuration + DB seed version | API/web/report đọc cùng nguồn; không hard-code các bản sao độc lập |

## 4 · Hai bộ giải

**Wind (Tier 1).** Seed the domain with a power-law profile, set velocity to zero inside solid
voxels, then correct the field to be divergence-free by the variational method: minimise the
deviation from the seed subject to `∇·u = 0`, which reduces to a Poisson equation for a Lagrange
multiplier λ, solved by successive over-relaxation with ω = 1.78 (spec `EXT-4`). Buildings enter
**only** through the six face coefficients, set to zero on a wall (spec BR-2). **No momentum
equation is solved** — that is what makes it two to three orders of magnitude cheaper than LES
(spec `EXT-5`), và cũng là lý do mô hình không tái tạo được cavity recirculation (spec *Ngoài phạm vi*).

Wind stage phải giữ **corrected face velocities** `uf`, `vf`, `wf` như output hạng nhất. Trường
cell-centred `u,v,w` chỉ phục vụ vector plot và phân tích; transport không được nội suy lại từ
chúng vì phép nội suy có thể phá tính divergence-free đã chứng minh ở face field.

Building-aware wind initialization now precedes the mass projection in every real FV run. Its versioned cavity/wake coefficients and bounded mean-strain scalar mixing are captured in run snapshots and exported metadata. Both transport implementations share variable face diffusivities and a combined stability bound. The viewer consumes denser samples reconstructed from the authoritative corrected faces. See [model scope and validation](WIND_MODEL.md).

**Transport (Tier 2).** Solve `∂C/∂t + ∇·(uC) − ∇·(K∇C) = S` in flux form: compute advective and
diffusive fluxes on cell faces, difference them, step explicitly. Advection is first-order
upwind, taking the value from the upstream cell; diffusion is central. Face fluxes are zeroed on
building walls and at the ground, and are open at the domain edge with clean inflow. Because what
leaves one cell is exactly what enters its neighbour, **mass is conserved to machine precision**
(spec AC-6, AC-7 và AC-29).

Transport kiểm positivity trên `updated` trước correction. Không dùng `maximum(C,0)` để làm test
xanh; giá trị âm vượt tolerance làm run thất bại. Nếu correction round-off được phép, mass delta
phải được ghi vào ledger. FV output là sản phẩm chính; Gaussian chỉ là lớp comparison.

## 5 · Các tình huống lỗi

| Failure | How it shows | Where it is caught |
| --- | --- | --- |
| Central differencing reintroduced | negative concentrations, checkerboard pattern | spec AC-8, AC-28; `NegativeConcentrationError` on the raw update, and the boundedness test |
| Wall leakage from a wrong face coefficient | plume appears downwind of a solid block | spec AC-5 |
| Array order transposed in a new function | plume travels along the wrong axis — and often *looks* plausible | the `[z,y,x]` contract and its unit test |
| Time step too large | values blow up within tens of steps | the CFL helper computes it; the realised Courant number is reported |
| SOR fails to converge | residual divergence stays above tolerance | run `failed/model` (exit 3), residual được ghi trong failure manifest để monolith lưu verification check |
| Emission inside a solid voxel | mass accumulates and can never leave | real CLI kiểm tra `S[solid]` và từ chối input trước khi chạy transport |
| Silent default building height | plausible geometry, wrong heights, no warning | spec BR-13 — height resolution fails closed |
| Web payload too large | viewer never loads | spec edge case *payload too large* — the exporter downsamples and records the factor |
| Numerical diffusion mistaken for physics | plume looks realistically wide; it is the scheme | spec BR-31 — giá trị phải được tính và báo cáo |
| Cell-centred wind được nội suy lại cho transport | flux transport không còn là field đã kiểm divergence | contract bắt buộc `uf,vf,wf`; integration test trên chính face field |
| Positivity được “đạt” nhờ clipping | test xanh nhưng mass và stability sai | kiểm giá trị thô trước correction; negative vượt tolerance làm run fail |
| Web mặc định vẫn là Gaussian | sản phẩm không chứng minh đóng góp voxel/building | release gate yêu cầu `model=fv` mặc định, Gaussian chỉ comparison |
| Config/DB/web dùng threshold khác nhau | kết quả và biểu đồ mâu thuẫn | một threshold source có version + consistency test |

## 6 · Trade-off và các phương án bị loại

**This is the section that matters.** A design with no rejected options is a design nobody chose.
Phân tích nguồn và so sánh đầy đủ nằm ở [`RESEARCH.md`](RESEARCH.md) §7; phần này là bản
tóm tắt kiến trúc.

### 6.1 Wind field

| Alternative | What it would buy | Why rejected |
| --- | --- | --- |
| **Full Röckle** — 7 empirical zones + mass consistency | cavity recirculation and street-canyon vortices, i.e. the single largest missing physics | ~15–20 person-days để dựng zone geometry theo nhà/hướng gió — vượt đường găng. **Là hướng nâng cấp sau MVP** |
| **CFD RANS** | real turbulence closure, separation behind bluff bodies | 4–6 weeks of mesh work before any dispersion, and model skill depends on a tuning constant whose optimum is case-dependent and unknown in advance |
| **LES / LBM** | the most accurate option available | 404–4 744 GPU-hours **per case**; the project needs several |
| **Eulerian CTM** | full chemistry, regional context | smallest practical cell ~1 km against this project's 5 m. EPA describe the model as *"instantly dilut[ing] point emissions across the entire volume of the grid cell"* — a structural limit, not a resolution setting |
| **No wind model** — uniform flow with a building mask | trivial | buildings would not deflect the flow, which removes the only reason to build a 3D model |

**Chosen: mass-consistent only.** The cheapest rung that still makes buildings change the flow.
The cost is explicit, and it is written into the spec's *Out of scope* list rather than
discovered later.

### 6.2 Transport scheme

| Alternative | Why rejected |
| --- | --- |
| **Central differencing** | unbounded; produces negative concentrations at a front. This was an *actual defect* in the first draft and is now prohibited by spec BR-5 |
| **Higher-order / flux-limited** (MUSCL, van Leer) | genuinely better — far less numerical diffusion — but a limiter is a research-grade step for a team learning numpy, and a subtly wrong limiter is much harder to detect than a wrong upwind sign |
| **Implicit time stepping** | removes the CFL cap, but needs a large sparse solve every step; at 500 000 cells that is a real memory burden and substantially complicates verification. The explicit scheme is retained; its actual runtime is measured in B3.4/B5.4 rather than assumed |
| **Lagrangian particles** | no numerical diffusion and no advective CFL limit, but needs a turbulence model this project does not have, and concentration recovery needs enough particles per voxel to be statistically stable |

**Chosen: explicit upwind finite volume.** Bounded, mass-conserving, about a hundred lines, and
every failure mode is visible in a 2D plot. The numerical diffusion it costs is quantified and
reported rather than absorbed (spec BR-31).

### 6.3 Grid resolution

5 m is not a preference. `RESEARCH.md` records NMSE rising **0.10 → 0.25 → 1.35** across
5 m → 10 m → 20 m against wind-tunnel data (spec `EXT-2`). Halving the cell multiplies memory by
8 and run time by roughly 16 — eight times the cells, twice the steps from CFL. 5 m sits at the
knee: fine enough that skill has not begun degrading quickly, while remaining small enough for a
laptop-scale benchmark. The actual per-scenario wall-clock is recorded in B5.4 rather than claimed in advance.

### 6.4 Web delivery

| Alternative | Why rejected |
| --- | --- |
| **CesiumJS voxel primitive** | the most "correct" answer — real ray-marched volume rendering — but a **draft extension on a side branch**, which Cesium's own documentation says *"is not final and is subject to change without Cesium's standard deprecation policy"*. Unacceptable against a fixed deadline |
| **Three.js from scratch** | full control, but no basemap, no geographic positioning and no camera controls without building them |
| **Qgis2threejs static export** | cheapest option, but little control over the height slider — the one interaction that carries the project's argument. **Retained as the fallback** |
| **Server-rendered toàn bộ viewer** | làm API phải dựng layer/HTML, khó tách tải tính toán và khó tận dụng GPU phía client |

**Chọn: deck.gl + MapLibre cho client, NestJS cho API.** Viewer dùng grid layer theo cao độ,
building extrusion, slider đổi active level và camera xoay/nghiêng 2D–3D. Lớp particle hiện tại
chỉ biểu diễn **gió nền của scenario** (`wind_from_deg`, `wind_speed_m_s`) và phải luôn mang nhãn
đó. Khi hoàn tất contract web cho `wind.nc`, API trả vector `u,v,w` downsampled theo `run_id`,
`z_m` và solid mask; lúc ấy viewer mới được gọi lớp này là **trường gió mô phỏng quanh công
trình**. API không render voxel và không chạy solver trong request HTTP.

### 6.5 Data interchange

NetCDF-4/CF vẫn là định dạng chuẩn cho tensor đầy đủ vì QGIS, ArcGIS Pro và Panoply đọc được.
PostgreSQL/PostGIS được bổ sung cho metadata, geometry, trạng thái run và truy vấn không gian;
JSON/GeoJSON/Parquet là payload nhẹ cho web. Không ép một định dạng làm mọi nhiệm vụ.

## 7 · Hướng phát triển

Thứ tự hiện hành theo spec/ROADMAP sau rà soát 27/10:

1. Review độc lập công thức vùng/comparison và đóng nghiên cứu lưới/dt; không đổi
   solver chỉ để có thêm tên thuật toán.
2. Mặt cắt đứng, kết quả theo tầng và export có metadata để làm rõ đóng góp voxel.
3. LoD render giảm geometry/culling thật, benchmark trước/sau và kiểm query bất biến.
4. Rà chất lượng height/fallback, error/loading/empty và khả năng bàn giao máy thứ hai.
5. Giảm nguồn chạy thật hoặc LoD2 có dữ liệu mái chỉ sau cổng khả thi, ghi rõ giữ/hoãn.
6. Wind-tunnel/field validation, Röckle đầy đủ, flux limiter, turbulence, transient và
   chemistry là hướng nghiên cứu về sau; mỗi mục cần thiết kế/kiểm chứng riêng. Không
   có căn cứ nói chi phí Röckle chỉ gấp đôi hoặc thêm một dataset là được “validated”.
7. Tối ưu executor/cache/object storage chỉ khi đo được nhu cầu; giữ monolith và
   contract artifact. Chưa cần hạ tầng phân tán hay 3D Tiles cho baseline hiện tại.

### Definition of done cho release mục tiêu 9+

### Trạng thái tích hợp production — 09/10/2026

Không thêm service/container: `SimulationModule` vẫn spawn Python CLI nội bộ.
Production dùng CG cho cùng hệ Poisson và CSR cho cùng FV explicit; reference SOR/direct
faces giữ để regression. Convergence gate mới từ chối run chưa steady dù subprocess có
artifact; verifier/persistence dùng chung cho executor và CLI `db:import-run`.
Importer kiểm scene checksum trùng seed, từ chối scene sensitivity và run đã tồn tại.
Migration `0003_production_results.sql` bổ sung gate `steady_state` và kind `wind_vectors`.

```mermaid
flowchart LR
    W[Web: chọn run và tầng] --> API[NestJS modular monolith]
    API --> EX[Internal executor: concurrency 1]
    EX --> PY[Python subprocess: corrected faces → FV → convergence]
    PY --> FILE[NetCDF / manifest / wind_vectors JSON]
    FILE --> CHECK[Checksum + verification gate]
    CHECK --> DB[(PostGIS: kết quả và spatial queries)]
    CHECK --> API
    DB --> API
    API --> W
```

Web nhận vector từ artifact endpoint đã kiểm checksum, đúng run_id/units/tầng và solid
mask, không biến metadata gió nền thành kết quả solver. Hạt gió lấy mẫu field downsample,
hiển thị tăng tốc ×6 và chặn solid/domain; không phải transport particle của PM2.5.
Pause/reduced-motion giữ hình tĩnh. Hai baseline thật và một run tạo bằng nút Chạy đã thành công;
[README – chạy và kiểm thử](../README.md) ghi cách kiểm tra và tái lập. Nghiệm thu release cuối vẫn thuộc A10/B10.

## Luồng phân tích, xuất kết quả và LoD — A9.2–A9.4 đã triển khai

```mermaid
flowchart LR
  subgraph CLIENT["Web GIS 3D — cùng origin"]
    MAP["MapLibre / deck.gl hiện có"]
    CUT["Mặt cắt khoảng cách–z + CSV · A9.3 đã có"]
    LOD["LoD render / culling · A9.4"]
    EXPORT["Ảnh + CSV có metadata · A9.2"]
  end
  subgraph APP["Một NestJS monolith"]
    CTRL["Results controller + DTO"]
    SVC["Results service + response schema"]
    REPO["Results model / SQL"]
    EXEC["SimulationModule / executor hiện có"]
    PY["Python child process: voxel → wind → FV → verification"]
  end
  PG[("PostgreSQL / PostGIS: grid XY + cột z")]
  FILE[("NetCDF / manifest / metrics")]
  CUT -->|"POST transect / transect/csv"| CTRL
  MAP --> CTRL
  CTRL --> SVC --> REPO --> PG
  SVC --> EXPORT
  MAP --> LOD
  EXEC --> PY --> FILE
  EXEC --> PG
```

Các mô-đun trên thuộc mã nguồn deploy chung, không tạo Python HTTP service,
broker hoặc dịch vụ transect riêng. API vùng/comparison/transect hiện hành ở spec BR-44–50.

| Lớp | Trách nhiệm | Điều không được làm |
|---|---|---|
| DTO/controller | Validate tuyến/z/bước lấy mẫu/giới hạn tải, status và OpenAPI | Không chạy solver hoặc nhét SQL trong controller |
| Service/schema | Run readiness, georeference, null/solid, response/provenance | Không dùng pixel màu để suy nồng độ |
| Model | Tra grid/cột nồng độ, giao XY và khoảng z, query có giới hạn | Không coi ST_Intersects XY là phép giao thể tích XYZ |
| Client | Vẽ tuyến, trục khoảng cách–z, legend, bỏ kết quả stale; LoD render | Không thay đổi tensor/height/mask khi zoom; không tính chính xác từ uint8 |
| Python/offline study | Analytic/grid/dt study, đối chiếu trên miền vật lý chung | Không so trực tiếp cùng chỉ số ở hai grid khác nhau |

**Phân biệt hiện tại và mục tiêu:** profile/slice/region/comparison, CSV vùng và vệt
gió theo solver và transect A9.3 đã có. A9.2/A9.4 đã bổ sung PNG có legend, CSV/JSON và LoD giảm geometry ngày 28/10.
`viewer-export.js` ghép canvas MapLibre/deck sau render, giữ snapshot và từ chối nếu đổi camera/run.
`map/viewer-lod.js` chọn ba mức, culling theo bounds có padding cho mái và cache theo tập nhà nhìn thấy.
Thân nhà giữ nguyên GIS LoD1; mức xa bỏ chi tiết mặt đứng, giữa giữ khoảng 1/4 cửa sổ, gần giữ đầy đủ.
Script `benchmark-lod.cjs` đo CPU/count và kiểm raw profile/CSV; `lod-benchmark.html` đo wall time renderer, không gọi là thời gian GPU riêng.
Giữ cửa sổ thủ tục, không thêm texture ảnh thật hoặc mái giả như dữ liệu khảo sát.

**Contract địa lý:** baseline dùng EPSG:32648 cho mét/diện tích, web WGS84 lon/lat;
không tuyên bố hỗ trợ mọi CRS chỉ vì schema có trường SRID. Z là trên mặt đất phẳng.
Ví dụ yêu cầu z=1,5 m ở baseline ánh xạ tầng k=0, tâm 1 m; z=2 m thuộc k=1,
z=100 m nằm ngoài miền nửa kín. Cần trả tâm ô thực, không đổi label thành dữ liệu 1,5 m.

**Chất lượng và chuẩn:** LoD1 geometry và LoD render là hai hợp đồng độc lập. LoD2 nếu
đủ dữ liệu mái phải có source/license/quality và version scene. Dùng mái vào solver cần
mask/run mới; API comparison A8 tiếp tục chặn mask/grid không khớp. CityJSON/CityGML
và 3D Tiles chưa là dependency hiện hành; không thêm máy chủ tile hay migration chỉ
để có tên chuẩn. Kiểm metadata NetCDF không tự chứng nhận tuân thủ CF.

**Kiểm thử:** TC-CUT ở model/API/UI; TC-LOD đo render và bất biến query; TC-GRID
ở Python/offline study; TC-EXP kiểm artifact/data/legend. Cấu trúc module giữ
`dto/`, `schemas/`, `controllers/`, `services/`, `models/`, adapter ở
`services/`; không tạo một file service gom mọi phép phân tích.

### Cổng đóng gói cuối

Luồng giảm nguồn B8.4/B9.2/A9.1 tái sử dụng `POST /runs`: DTO kiểm {1,0.8,0.6},
service ghi `run.emission_multiplier` trong config snapshot JSONB. Executor dùng snapshot
đó cho cả lần đầu và retry, Python nhân S trước FV/mass ledger, không sửa input NetCDF.
Manifest mang hệ số trong scenario; verifier đối chiếu config đã checksum trước persistence.
Model đọc hệ số từ snapshot (run cũ mặc định 1), không thêm bảng/scenario hoặc service.
Summary/comparison và export cung cấp hệ số; web dùng select có nhãn và tên run giảm nguồn.
Script nghiên cứu gọi cùng API cho hai mùa × ba preset, kiểm artifacts và so toàn trường;
không dùng volume uint8 hay slider Minh họa làm số liệu nghiên cứu. Contract/tolerance ở spec BR-63–66.

Kiến trúc chỉ được coi là hoàn thành khi một môi trường sạch thực hiện được chuỗi:

```text
docker compose up
→ khởi động monolith + PostGIS, migrate + seed
→ POST /runs
→ monolith spawn Python subprocess tạo wind/FV artifacts
→ verification gate PASS
→ spatial queries trả kết quả có index evidence
→ web mở cảnh GIS 3D và mặc định hiển thị FV
```

Release phải truy vết được từ báo cáo/artifacts: `run_id`, commit/model version, input hash, manifest/checksum,
verification report, query plans, sensitivity table, external cross-check và các hình/bảng dùng
trong báo cáo. Thiếu một mắt xích thì đó là prototype hoặc plan, chưa phải sản phẩm hoàn thành.
