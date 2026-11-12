# User Research and Personas

This part of the UX specification shows who NVC Maps is for and what these people struggle with today. The personas at the end are built from these findings. Terms follow the glossary of the business analysis: capture, visual mesh, collision mesh, map package, job, rejection, walk check.

## 1. Research Goal and Questions

**Goal.** Find out how people who want a real place inside a game get it today, where the process breaks, and what they expect from a capture tool. The findings check the persona from the business analysis (section 2.2), which was built without user data (risk R6), and add a second persona for the capture role.

Research questions:

| Code | Question | Why it matters for the UX |
|------|----------|---------------------------|
| RQ1 | Why do people want a scan of a real place in a game? | Sets the user goal that every scenario starts from |
| RQ2 | What breaks between a finished scan and a playable level? | Shows which steps the product has to take over |
| RQ3 | What goes wrong during capture, and when does the user find out? | Defines the recording and capture-check screens |
| RQ4 | What do people pay in money and time to get a usable file? | Shows what the user compares the product with |

## 2. Method

**Method: qualitative content analysis of public user texts (desk research).** Interviews and surveys were not run. Public reviews and forum posts are written without a researcher's prompt, describe real attempts, and can be checked by anyone through the link.

**Procedure.**

1. Sources were chosen for two groups of people: users of phone 3D scanners and game developers who use scans or import meshes into an engine.
2. Every page was read on 11 November 2026, and each relevant statement was saved word for word with its link.
3. Statements were coded with a fixed codebook (Table 1). Statements that did not fit a code but matter for a place-scale product were marked as "other".
4. Codes were counted by source, and repeated problems were turned into insights (section 4).

Table 1. Codebook

| Code | Theme |
|------|-------|
| A | Export to engines and 3D tools, file formats |
| B | Heavy mesh, file size, cropping and cleanup |
| C | Holes, warped or missing geometry, drift |
| D | Scale and measurement accuracy |
| E | Capture difficulty: failed scans, rescans, unclear reasons |
| F | Paywall or subscription for export |
| G | Time spent on processing or fixing |
| H | Collision for imported meshes |
| O | Other: orientation, centring, pivot |

**Why this method fits.** RQ2 and RQ3 are about problems that people report on their own after a failed attempt. Reviews and forum threads hold many such reports, and the method needs no recruitment. It cannot ask follow-up questions, so the findings show which problems exist, not how often they happen to all users.

## 3. Sample and Context

Table 2. Sources

| Group | Source | Size | Context |
|-------|--------|------|---------|
| Scanner users | App Store reviews of Polycam (4.6, 44K ratings) | 10 reviews | US store, reviews shown on the page, 2021–2025 |
| | App Store reviews of Scaniverse (4.8, 12K ratings) | 10 reviews | Same |
| | App Store reviews of KIRI Engine (4.4, 1.3K ratings) | 10 reviews | Same |
| | App Store reviews of RealityScan (3.8, 350 ratings) | 10 reviews | Same |
| Game developers | itch.io devlogs where a scan became a level: Last Loop (Unity, 2025), Hanaa (Unity, about 2025) | 2 devlogs | Solo developers of games in development |
| | Make Games South Africa thread on phone photogrammetry for games (2017) | 1 thread, 4 authors | Hobbyists, Unity |
| | Godot forum threads on collision for imported GLB and meshes (2024–2026) | 5 threads | Godot 4.3–4.6 users |
| | Rising World forum thread on scanning objects into a game and VRChat (2022–2023) | 1 thread | Players who mod games |

In total: 40 reviews and 9 threads or devlogs. One review page (appshunter.io) refused access and one article had no reader comments; both are left out. Reviewer nicknames are not quoted here: a review is identified by its title, date and link.

## 4. Findings

Table 3. How often each problem appears

| Code | Scanner reviews (of 40) | Game developer texts (of 9) |
|------|-------------------------|-----------------------------|
| E. Failed capture, rescans, unclear reason | 8 | 3 |
| F. Paywall for export | 8 negative, 4 praise free use | 1 |
| C. Holes, warping, drift | 5 | 2 |
| B. Heavy mesh, cleanup, cropping | 4 | 2 |
| A. Export or raw data wanted | 12, of them 1 game engine (Unreal) | 9, all about a game or engine |
| H. Collision for imported meshes | 0 | 6 |
| O. Orientation, centring, pivot | 3 | 1 |
| D. Scale and accuracy | 3 | 1 |

The Godot threads were found by searching for collision problems, so code H shows what goes wrong, not how often it happens.

### Finding 1. Scanner apps are not built for game levels (RQ1, RQ2)

Only one of 40 reviews mentions a game engine, and it describes the scan as raw material: "What I scan is never my final product. It's a fantastic starting point."[^r3] Reviewers export to SketchUp, Fusion 360 and Sketchfab, or measure rooms. Game developers who use scans rebuild the level around them. The Last Loop developer used the scan "as a foundation to build the level around — treating it like a 3D blueprint" and then "replaced most of the mesh with Synty low-poly modular pieces to clean up geometry and get performance back up."[^lastloop]

**Need:** a result that is already a level, not a model that needs rebuilding.

### Finding 2. People learn that a capture failed too late, and without a reason (RQ3)

Failures are found after processing or upload. One user said a capture "failed on the server during processing. it was very unclear *why* it had failed", tried again "and again!", and only later found the hint "make sure to get your subject from all angles".[^p10] Another had "to reattempt 10-15 minute scans like 5 or 6 times to finally get a successful scan".[^p4] A phone photogrammetry user gave up after "taking 100+ images and then it failing".[^msa] The one positive note about capture is live feedback: "The feedback you get while scanning is so helpful for seeing where more detail is needed."[^s3]

**Need:** a check on the phone before sending, and a reason in one phrase that says what to do next.

### Finding 3. Large spaces, glass and long walls break scans (RQ3)

"Polycam didn't like large spaces or glass — windows would often come out warped or missing, and long walls would stop scanning halfway through."[^lastloop] Scanner reviews describe "geometrical shift mid scan"[^p4], "chunks of a scan are missing"[^s2] and a mesh that "completely left out the middle 60 percent"[^r4]. Reflective surfaces "don't capture well at all".[^msa]

**Need:** a small, bounded zone and a clear instruction on what to capture and what to avoid.

### Finding 4. A raw scan is heavy and needs cleanup before an engine (RQ2, RQ4)

Developers report "Huge file sizes and bad pivot points on exports" and "Rebuilding clean geometry from rough models".[^lastloop] Decimation is a known pain: "Often the retopology process kills the UV map."[^msa] Scanner users ask for better cropping; one compares an app with others that let you erase unwanted parts so that the model "recenters and orients correctly".[^r2]

**Need:** a visual mesh within a polygon budget, centred, with the up axis fixed, ready to drop into a scene.

### Finding 5. Collision is a separate, recurring stumbling block (RQ2)

Godot users get stuck making an imported mesh solid: "We also cannot generate collision in .glb"[^g6], "The player always phases through the boat collider no matter the layers and masks i use"[^g7], and doing it by hand "requires a lot of manual labor to just do to every one of the meshes".[^g6] Answers point to trimesh shapes "for the cost of performance"[^g4] or to heightmaps for terrain.[^g5] The Hanaa developer built a terrain collider from a scan "by sampling heights with ray casts in a custom editor script".[^hanaa]

**Need:** a separate simplified collision mesh in the package, and a way to see that a character stands on it before importing.

### Finding 6. Export behind a paywall frustrates hobbyists (RQ4)

"now it costs $150/year to export which is totally unreasonable for a DIYer like me".[^p4] Free export is the most praised feature of Scaniverse: "everything I wanted to do was built in and FREE to use!!!"[^s5]

**Need:** the map package can be downloaded without an extra step or plan. Pricing is outside the scope of this release (business analysis, section 2.3), so this is recorded as a constraint for later.

### Finding 7. Real size is trusted and wanted (RQ2)

One reviewer checked a room scan against a laser meter: "there was only a 1-2 cm difference between them."[^p5] Another asks for a way to level a model scanned on a slope.[^s2]

**Need:** the map stays in sensor metres, and the manifest says so; the game developer chooses the character scale.

## 5. From Findings to Product Decisions

Table 4. Traceability: finding → need → design decision

| Finding | Need | Decision in NVC Maps | Where in the UX |
|---------|------|----------------------|-----------------|
| 1 | A level, not a raw model | The package holds a visual mesh and a collision mesh | Scenario 2, report screen |
| 2 | Check before sending, a reason in one phrase | Capture check on the phone; rejection text names the next step | Scenario 1, capture check and "Better to recapture" screens |
| 3 | A small bounded zone | Fixed 0.8 × 0.8 m zone frame, walk-around hint, "floor, desk or model" rule | Recording screen |
| 4 | Budgeted, centred, Y-up mesh | Triangle and file-size budgets, centring, manifest with axes | Report screen |
| 5 | Ready collision and proof that it works | `collision.glb` in the package; walk check in the browser | Map view screen |
| 6 | Download without a paywall | Package download from the report, no plan selection | Report screen |
| 7 | Real size | Sensor metres, scale 1 in the manifest | Report screen |

## 6. Personas

Two personas cover the two roles of the business analysis: the capture operator and the map builder. In a small team one person can play both, which is why the business analysis keeps one persona; the UX specification separates them because each role uses its own screens.

### Persona 1. Anya, the map builder

**Anya, 24, indie developer.** Makes small games in Godot in her spare time and takes part in 48–72-hour game jams. Takes 3D models from free libraries and finds Blender hard. Owns an iPhone 15 Pro.

- **Goal:** get a level with real texture within a couple of hours of a jam, for example from her own desk.
- **Behaviour:** tries tools quickly, drops them when the first result needs an evening of fixing; reads Godot forums when something does not work.
- **Frustrations, from the research:**
  - scans need rebuilding before they are playable (finding 1, Last Loop devlog);
  - collision for an imported GLB is unclear, and the character falls through (finding 5, Godot threads);
  - heavy files with bad pivots (finding 4).
- **What she needs from NVC Maps:** a package that drops into Godot as is, with collision, centred and in metres; a walk check before she imports it.
- **Screens she uses:** upload, job list, report, map view.

### Persona 2. Max, the capture operator

**Max, 31, hobbyist world builder.** Builds small worlds for VRChat and mods for sandbox games in the evenings. Has scanned objects and rooms with Polycam and Scaniverse and has paid for one subscription. Owns an iPhone 14 Pro.

- **Goal:** capture a corner of a real place once and know right away that the capture is good enough.
- **Behaviour:** brings real objects and places into games and VRChat, as the Rising World forum author does[^rw]; experiments with capture technique; will retry, but loses patience after a few long failed attempts.
- **Frustrations, from the research:**
  - finds out about a failed scan after processing and does not know why (finding 2, Polycam reviews);
  - large spaces, glass and long walls break scans (finding 3, Last Loop devlog);
  - pays to export (finding 6).
- **What he needs from NVC Maps:** clear framing of what to capture, a check before sending, and a one-phrase reason with "Recapture" when the capture is not usable.
- **Screens he uses:** recording, capture check, "Better to recapture", my maps, "Open in browser".

## 7. Limitations

- The sample is small: 10 reviews per app, as shown on the store page, and 9 developer texts. Counts show which problems exist, not how common they are.
- Reviews are self-selected: people write after a strong experience, good or bad.
- Most scanner reviewers are not game developers. Their reports support findings 2, 3 and 6; findings 1, 4 and 5 rest on the developer texts.
- The personas' names, ages and devices are illustrative. Goals and frustrations come from the sources.
- Interviews are still planned to confirm the personas (business analysis, risk R6).

[^r3]: RealityScan, App Store review "I LOVE this app and use it for pro stuff", 08.12.2022, <https://apps.apple.com/us/app/realityscan-mobile/id1584832280?see-all=reviews>.
[^lastloop]: Cl0uds, "Devlog #1: Scanning the Real World", Last Loop, itch.io, 03.03.2025, <https://cl0uds-666.itch.io/last-loop/devlog/945912/devlog-1-scanning-the-real-world>.
[^p10]: Polycam, App Store review "cool app", 25.03.2023, <https://apps.apple.com/us/app/polycam-3d-scanner-lidar-360/id1532482376?see-all=reviews>.
[^p4]: Polycam, App Store review "Encrapification over time", 23.11.2024, same page.
[^msa]: "Experimenting with home photogrammetry (3D scanning) on a budget ($free)", Make Games South Africa, January 2017, <https://makegamessa.com/discussion/4602/experimenting-with-home-photogrammetry-3d-scanning-on-a-budget-free>.
[^s3]: Scaniverse, App Store review "Blown away. Better than the paid apps.", 08.06.2025, <https://apps.apple.com/us/app/scaniverse-lidar-3d-scanner/id1541433223?see-all=reviews>.
[^s2]: Scaniverse, App Store review "Best App I could find", 26.10.2022, same page.
[^r4]: RealityScan, App Store review "Needs more development…", 06.12.2022, same page as note 1.
[^r2]: RealityScan, App Store review "Underwhelmed", 02.12.2022, same page as note 1.
[^g6]: "Very bad 3D pipeline", Godot Forum, 05.09.2026, <https://forum.godotengine.org/t/very-bad-3d-pipeline/143839>.
[^g7]: "CharacterBody3D not colliding with glb import created StaticBody3D", Godot Forum, 26.09.2025, <https://forum.godotengine.org/t/characterbody3d-not-colliding-with-glb-import-created-staticbody3d/123394>.
[^g4]: "Making CollisionShapes for complex imported models", Godot Forum, 27.08.2024, <https://forum.godotengine.org/t/making-collisionshapes-for-complex-imported-models/79774>.
[^g5]: "Mesh Colliders Help?", Godot Forum, 17.05.2026, <https://forum.godotengine.org/t/mesh-colliders-help/138811>.
[^hanaa]: mobilelast, "Sandbox Photogrammetry", Hanaa, itch.io, about 2025, <https://mobilelast.itch.io/hanaa/devlog/906242/sandbox-photogrammetry>.
[^s5]: Scaniverse, App Store review "Great for what I do", 05.09.2023, same page as note 6.
[^p5]: Polycam, App Store review "By Far the Best Lidar Multi-Room Plan Scanner by One-Time", 5 January (year not shown), same page as note 3.
[^rw]: "Photogrammetry & 3D Scanning", Rising World forum, 22.04.2022–11.03.2023, <https://forum.rising-world.net/thread/11855-photogrammetry-3d-scanning>.
