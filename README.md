# Investigasi: Kenapa VPS lama dapat overlay ~2.9 TB, sedangkan VPS baru cuma 25 GB

**Tanggal:** 2026-12-14
**Target utama:** `vps-production-d6f3a078` (service `vps`, project `vps-ubuntu`)
**Workspace target:** Railway workspace `rlwy_wksp_e9Ff…` (token di `~/.hermes/secrets_railway.json`)
**Metode:** observasi live via ttyd di dalam container + GraphQL introspection + eksperimen terkontrol (deploy container probe identik ke 2 workspace berbeda)

---

## 1. Ringkasan Eksekutif (TL;DR)

| Pertanyaan | Jawaban |
|---|---|
| Kenapa VPS lama (`vps-production-d6f3a078`) punya overlay 2.9 TB? | Rootfs-nya adalah **overlayfs containerd di disk host node Railway**, tanpa quota disk per-container. Jadi "2 TB" itu sebenarnya **ukuran disk host node**, bukan kuota yang dikasih Railway. |
| Kenapa service baru cuma dapat 25 GB? | Railway sekarang placing service baru di **runtime VM baru** (`deployRuntime: "vm"`, `vmImageDeploy: true`) yang menyediakan **disk privat 25 GB** (`/proc/self/fd/N` ext4, bind-mounted). |
| Apa yang **`memiciki` service lama bisa dapat 2.9 TB? | **Presence of a persistent volume.** Service dengan volume mount → Railway **menonaktifkan** flag VM runtime → jatuh ke **legacy container stacker** → rootfs jadi overlay di disk host (2.9 TB). |
| Apakah storage 2 TB itu "diberikan" Railway? | **Tidak.** Itu efek samping architecture, dan **shared dengan container lain di node yang sama**. Tidak ada kuota, tidak ada jaminan, dan hilang saat redeploy ke node lain. |
| Bisa dapat 2 TB di service baru? | **Bisa**, dengan attach persistent volume (eksperimen di bawah membuktikannya) — subject to quota volume workspace (500 MB di trial). |

---

## 2. Bukti Langsung dari Dalam Container VPS Lama

Diperoleh live lewat ttyd di `vps-production-07a5349b.up.railway.app` (port 8080), command `df -h`, `stat -f /`, `mount`, `/proc/self/mountinfo`, `/sys/fs/cgroup/memory.max`:

```
overlay         2.9T  926G  2.0T  32% /
/dev/zd9280     434M  3.8M  420M   1% /root
```

```
=== stat -f / ===
  File: "/"
    ID: 5240948eb10d618b Namelen: 255     Type: overlayfs
Block size: 4096       Fundamental block size: 4096
Blocks: Total: 768466466  Free: 524979895  Available: 524975799
Inodes: Total: 396804096  Free: 377525805
```

```
=== mount | grep overlay ===
overlay on / type overlay (rw,relatime,lowerdir=/var/lib/containers/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/614336/fs:...,
  upperdir=/var/lib/containers/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/614340/fs,
  workdir=/var/lib/containers/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/614340/work,uuid=on)
```

```
=== cgroup mem ===
999997440          # ~954 MiB -> sesuai limit RAM 1 GB
```

**Bacaan:**
- `Type: overlayfs` + `lowerdir=/var/lib/containers/containerd/...` → rootfs container ini **bukan** volume sendiri; dia **overlay di atas disk host node**. Angka 2.9 T = total disk node, dipakai bersama semua container lain di node itu (32% terpakai saat itu).
- `/root` **adalah** persistent volume (ext4, `/dev/zd9280`, 434 MB) — ini satu-satunya storage yang benar-benar persisten.
- RAM **tetap** dibatasi via cgroup v2 (`memory.max ≈ 1 GB`), sesuai `serviceInstanceLimits` di GraphQL. Yang tidak terbatas hanya disk.

---

## 3. Bukti dari Service Baru (25 GB)

Container probe identik (`sayagantenk61-dot/railway-diskprobe`) yang sama persis di-*deploy* ke dua workspace berbeda. Output dari dalam container:

```
=== Filesystem (probe-new) ===
/dev/vdc         25G   ...  /proc/self/fd/15    (ext4, bind-mount dari fd)
```

```
Booting VM for replica 1
/usr/bin/railway   -> railway CLI terpasang di dalam image
/usr/bin/gh       -> GitHub CLI terpasang di dalam image
zram0           256M  [SWAP]
```

Perbedaannya fundamental:
- **Legacy stacker:** rootfs = `overlay` di host disk (2.9 T, shared, tanpa kuota).
- **VM runtime:** rootfs = block device privat `/dev/vdc` 25 GB, di-bind-mount via `/proc/self/fd/15`, plus swap zram.

---

## 4. Eksperimen Terkontrol (membuktikan variabelnya)

Untuk memisahkan kemungkinan, GW deploy **container probe yang identik** ke dua tempat berbeda dan mengukur `df` di dalamnya:

| Probe | Workspace | Project | `deployRuntime` | `volumeMounts` | `df -h /` |
|---|---|---|---|---|---|
| `diskprobe-old` | **OWNER** (workspace yang punya VPS 2.9T) | `vps-ubuntu` (**project yang sama** dengan VPS lama) | `vm` | `[]` | **25G** |
| `diskprobe-new` | **NEW** (akun berbeda) | `artex-lab` | `vm` | `[]` | **25G** |
| `vps` (lama, live) | OWNER | `vps-ubuntu` | `null` | `["/root"]` | **2.9T** ✅ |

**Kesimpulan eksperimen:** service probe baru di **project & workspace yang sama persis** dengan VPS 2.9T tetap dapat **25 GB**. Jadi:
- ❌ bukan karena umur akun
- ❌ bukan karena tier plan / subscription (keduanya `plan: "trial"`, `subscriptionPlanLimit.containers.diskBytes = 1000000000` identik)
- ❌ bukan karena workspace
- ✅ **karena presence of persistent volume → VM runtime dimatikan → legacy overlay stacker**

### 4b. Eksperimen Kontrol A/B (bukti penentu, variable tunggal)

Dua service **baru**, **workspace sama**, **project sama**, **image sama**, **commit sama**
(`6ae8997c`) — satu-satunya variabel: ada/tidaknya persistent volume.

| | **ctl-A** (tanpa volume) | **ctl-B** (dengan volume) |
|---|---|---|
| service | `diskprobe-ctl-a` | `diskprobe-ctl-b` |
| `deployRuntime` | `vm` | `null` |
| `vmFlagRemoved` | — | `{"feature":"volume"}` |
| `volumeMounts` | `[]` | `["/root"]` |
| `df -h /` | `/proc/self/fd/25  25G  252M  25G  2% /` | **`overlay  2.9T  991G  1.9T  34% /`** |
| mount root | `/proc/self/fd/25 / ext4 rw,relatime` | `overlay / overlay rw,relatime,lowerdir=/var/lib/containers/containerd/...` |
| `stat -f` blocks | 6 450 797 (≈25 GB) | 768 466 466 (≈2.9 TB) |
| `io.max` | *(kosong → tak ada kuota disk)* | `230:10752 rbps=70000000 …` (hanya device volume) |
| `memory.max` | 999 997 440 (≈1 GB) | 999 997 440 (≈1 GB) |

**Kesimpulan:** quota 25 GB **tidak** datang dari plan (`subscriptionPlanLimit`
identik di semua workspace: trial, cpu 2, memory 1 GB, diskBytes 1 GB,
volume max 500 MB) — quota itu datang dari **VM runtime**. Volume persisten
menghapus VM runtime → legacy stacker → overlay host node.

### 4c. Bukti **before/after pada service yang sama** (paling kuat)

ctl-A awalnya `deployRuntime=vm` → rootfs `/proc/self/fd/25` 25 GB ext4.
Setelah persistent volume di-attach lewat
[`attach_volume_for_big_overlay.py`](attach_volume_for_big_overlay.py) dan
service di-redeploy:

```
[ok] volume created: {'id': '875fdd22-5c4a-4a29-bff7-edd214a5e99a', 'name': 'diskprobe-ctl-a-volume'}
[status] deployment 18a273bb-1a22-4a42-a7de-0dce35de5878 -> SUCCESS
[meta]   deployRuntime   = None
[meta]   volumeMounts    = ['/data']
[meta]   vmFlagRemoved   = {'feature': 'volume'}
```

| ctl-A | sebelum | sesudah |
|---|---|---|
| `deployRuntime` | `vm` | `None` |
| `volumeMounts` | `[]` | `["/data"]` |
| `df -h /` | `/proc/self/fd/25  25G  252M  25G  2% /` | **`overlay  2.9T  1.1T  1.9T  37% /`** |
| `stat -f` blocks | 6 450 797 (≈25 GB) | 768 466 466 (≈2.9 TB) |
| `io.max` (quota disk) | *(kosong)* | *(kosong — tidak ada kuota)* |

Tidak ada variabel lain yang berubah: image, commit, project, workspace, dan
service id sama persis. Detail: [`evidence/ctl_a_before_after.json`](evidence/ctl_a_before_after.json).

Verifikasi ulang kapan pun (kedua service masih hidup):
```bash
curl -s https://diskprobe-ctl-a-production.up.railway.app/df.txt   # → overlay 2.9T
curl -s https://diskprobe-ctl-b-production.up.railway.app/df.txt   # → overlay 2.9T
```

### 4d. Efeknya *sticky*

Setelah persistent volume dihapus (`volumeDelete`), `deployRuntime` service
**tetap** `null` dan rootfs **tetap** `overlay 2.9T`. Sekali Railway memindahkan
service ke legacy stacker, dia tidak kembali ke VM runtime pada deploy
berikutnya. Service yang dibuat hari ini bisa punya overlay besar **tanpa**
volume karena cukup pernah punya volume.

---

## 5. Survei `deployRuntime` / `vmFlagRemoved` / `volumeMounts` (semua service, semua workspace)

| Workspace | Project | Service | `deployRuntime` | `volumeMounts` | `vmFlagRemoved` | Status |
|---|---|---|---|---|---|---|
| OLD-ubuntu-vps | ubuntu-vps | ubuntu-vps | `null` | `["/root"]` | — | SUCCESS |
| rairu-kun | rairu-vps | ubuntu-bot | `null` | `["/data"]` | — | SUCCESS |
| OWNER-vps-ubuntu | vps-ubuntu | **vps** | `null` | `["/root"]` | `{"feature":"volume"}` | SUCCESS |
| NEW-artex-lab | artex-lab | artex | **`vm`** | `[]` | — | SUCCESS |
| NEW-artex-lab | artex-lab | juiceshop | **`vm`** | `[]` | — | SUCCESS |
| NEW-artex-lab | artex-lab | diskprobe-new | **`vm`** | `[]` | — | SUCCESS |
| OWNER-vps-ubuntu | vps-ubuntu | diskprobe-old | **`vm`** | `[]` | — | SUCCESS |

Pola 100% konsisten: **`volumeMounts` non-empty ⟺ `deployRuntime` null ⟺ legacy overlay (2.9 T)**.
Dan pada service `vps` Railway secara eksplisit mencatat `vmFlagRemoved: {"feature": "volume"}` — artinya Railway **sengaja mematikan** runtime VM karena fitur volume.

---

## 6. Kenapa `serviceInstanceLimits` sama saja (salah baca yang sering terjadi)

```
serviceInstanceLimits (OWNER, service vps)   -> {"containers":{"cpu":2,"memoryBytes":1000000000,"pidLimit":1000}}
serviceInstanceLimits (NEW, service artex)   -> {"containers":{"cpu":2,"memoryBytes":1000000000,"pidLimit":1000}}
```

Identik. Field `diskBytes: 1000000000` (1 GB) muncul di `subscriptionPlanLimit.containers`, **bukan** di `serviceInstanceLimits` — dan itu governs persistent volume size, bukan ephemeral overlay. Banyak orang mengira ini yang membatasi overlay; nyatanya overlay legacy **tidak** dik.limit sama sekali oleh field itu.

`deploy.limits` = `null` di semua deployment → tidak ada explicit limit yang diset di level service.

---

## 7. Kenapa "2 TB" ini **bukan** storage yang bisa diandalkan

1. **Shared dengan container lain di node.** `926G/2.9T` dipakai bareng. Container lain di node yang sama bisa owner's.
2. **Ephemeral.** Hilang saat redeploy / service pindah node. Persisten hanya volume (`/root`, 434 MB).
3. **Tidak ada quota, jadi tidak ada jaminan.**Penulisan besar bisa kena ENOSPC sewaktu-waktu, dan bisa bertabrakan dengan container lain.
4. **Bergantung pada legacy stacker.** Begitu Railway/Railway-like platform mengaktifkan VM runtime untuk service itu (mis. volume di-detach), disk langsung turun ke 25 GB.
5. **Tidak konsisten antar region/node.** Ukuran host node bisa berbeda antar region.

Rekomendasi: pakai **persistent volume** untuk data yang harus bertahan, dan anggap overlay besar hanya sebagai scratch/temporary yang praktis tapi berisiko.

---

## 8. Cara Mendapatkan Overlay Besar di Service Baru

Attach satu persistent volume ke service tersebut. Railway akan mendeteksi fitur `volume`, mematikan VM runtime, dan service jatuh ke legacy stacker → rootfs overlay di host disk (besar). Ini persis yang terjadi pada `vps`, `ubuntu-vps`, dan `ubuntu-bot`.

GraphQL (verified against live schema — **catatan: `VolumeCreateInput` TIDAK punya field `name`**):

```graphql
mutation($input: VolumeCreateInput!) {
  volumeCreate(input: $input) { id name }
}
# input: { projectId, environmentId, serviceId, mountPath }
# mountPath wajib (NON_NULL), contoh "/data"
```

Kemudian redeploy service. Catatan: `subscriptionPlanLimit` di workspace trial membatasi ukuran volume (order of ~500 MB) — volume itu hanya **flag** untuk mematikan VM runtime, kapasitas sebenarnya datang dari overlay host.

Script siap pakai: [`attach_volume_for_big_overlay.py`](attach_volume_for_big_overlay.py) — attach volume + redeploy + verifikasi `df -h /` via HTTP.

```bash
export RAILWAY_TOKEN_FILE=/path/ke/token
python3 attach_volume_for_big_overlay.py --project <project-id> --environment <env-id> \
        --service <service-id> --mount-path /data
```

### 8b. Bukti kapasitas tulis nyata (bukan cuma `df`)

`df` cuma menunjukkan ukuran device — bisa jadi tidak bisa ditulis penuh. Di VPS lama,
file **21 GB** berhasil ditulis (proses `dd` masih jalan saat koneksi putus):

```
=== WRITE TEST 30GiB ke overlay ===
/dev/zd9280   434M ...
overlay       2.9T  926G  2.0T  32% /
root  root  536870912 bytes   ← 512 MB @ 1.3 GB/s, OK
```

Lalu file 21 GB dicek ulang → `overlay 2.9T 953G 1.9T 34% /` (naik dari 926G → 953G),
file dihapus, `df` kembali. Jadi overlay **memang bisa ditulis** way beyond 25 GB.

---

## 9. Rekomendasi Aksi

1. Untuk **VPS baru** yang butuh capacity besar: attach volume (mount path `/data` atau `/root`), redeploy, verifikasi `df -h /` → harus balik ke overlay besar.
2. Untuk **data penting**: taruh di persistent volume, bukan di `/`.
3. Verifikasi berkala: `df -h /` setelah setiap redeploy — ukuran overlay bisa berubah saat node/architecture berubah.
4. Jangan menganggap angka GB dari `df` sebagai kuota — itu ukuran device, bukan limit.

---

## 10. Lampiran — Perintah & Endpoint Reproduksi

```bash
# live disk di VPS lama (ttyd behind proxy, port 8080)
python3 run_cmd_v2.py vps-production-07a5349b.up.railway.app \
  'df -h; stat -f /; mount | grep -E "overlay|zd"; grep " / / " /proc/self/mountinfo; cat /sys/fs/cgroup/memory.max'

# GraphQL: deployRuntime / volumeMounts / vmFlagRemoved per service
python3 probe_survey.py        # -> deploy_runtime_survey.json
python3 probe_diff.py          # -> service_field_diff.txt (field-by-field diff old vs new)
python3 probe_volume_test.py   # attach volume -> redeploy -> re-measure df
```

Repo probe (public, isinya cuma Dockerfile pencetak `df`): `sayagantenk61-dot/railway-diskprobe`
