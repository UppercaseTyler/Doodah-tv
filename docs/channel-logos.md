# Channel logo sources

Official HTTPS image URLs selected for the private channel configuration. Some images are hosted by their owners; the four full-name PNGs listed below are bundled for HTTPS hosting through GitHub. Third-party artwork is excluded from Doodah’s GPL license; see [the artwork notice](../assets/logos/THIRD-PARTY.md). Checked November 9, 2026.

| Channels | Organization | HTTPS image |
| --- | --- | --- |
| 101 | Oakland Zoo Giraffes | [Image](https://raw.githubusercontent.com/UppercaseTyler/Doodah-tv/main/assets/logos/oakland-zoo.png) |
| 102, 103, 104 | Cheyenne Mountain Zoo | [Image](https://www.cmzoo.org/apple-touch-icon.png) |
| 105 | Victoria Zoo Giraffes | [Image](https://raw.githubusercontent.com/UppercaseTyler/Doodah-tv/main/assets/logos/melbourne-zoo.png) |
| 106 | Holnicote Estate Beaver Lodge | [Image](https://static.nationaltrust.org.uk/nt-front-end/images/apple-touch-icon.png) |
| 107 | Big Bear Bald Eagle Cam | [Image](https://friendsofbigbearvalley.org/wp-content/uploads/2025/08/Cleared-Logo-1.png) |
| 201 | Seattle Aquarium Otters | [Image](https://www.seattleaquarium.org/wp-content/uploads/2023/05/Seattle-Aquarium-favicon-300x300.png) |
| 202 | Moody Gardens Penguin Cam | [Image](https://raw.githubusercontent.com/UppercaseTyler/Doodah-tv/main/assets/logos/moody-gardens.png) |
| 203, 204, 205, 206, 207 | Georgia Aquarium | [Image](https://raw.githubusercontent.com/UppercaseTyler/Doodah-tv/main/assets/logos/georgia-aquarium.png) |
| 109, 110 | Toledo Zoo | [Image](https://www.toledozoo.org/apple-touch-icon.png) |
| 111–114 | NamibiaCam / Gondwana | [Official channel artwork](https://yt3.googleusercontent.com/uHOBxP8P0mu0GKcRMxeT12ayNE6miNaAm7u1eyRNzDq3YNlUrs-UPPjRV2NE8ht1UiRwKkRmThw=s900-c-k-c0x00ffffff-no-rj) |

Oakland, Melbourne, Moody Gardens, and Georgia Aquarium use full-name artwork rendered from their official websites. Moody Gardens has a white background for contrast. Holnicote uses National Trust branding. Cheyenne retains its giraffe icon; Seattle, Toledo, and Big Bear retain their existing artwork. The new PNGs need to be pushed to GitHub before deploying their configuration URLs; Plex rendering still needs verification after deployment.

Missing or blank `logo` values and missing local files use the HTTPS Doodah logo. Remote URLs are passed through: a later outage or URL change at the image host does not automatically trigger fallback.

## Nature channel additions — December 17, 2026

These private channel entries use existing HTTPS artwork hosted by their operators or their official YouTube channels. No new logo files or GitHub image URLs are required. The channel avatars were inspected at 900 × 900; Africam uses its official transparent PNG wordmark. These remote images retain their owners’ copyrights and trademarks.

| Channels | Organization | HTTPS image |
| --- | --- | --- |
| 115 | Africam — Stony Point penguins | [Image](https://africam.com/wp-content/uploads/2024/10/africam-logo.png) |
| 116 | Kaikuva — Nuuksio | [Image](https://yt3.googleusercontent.com/ytc/AIdro_kCXpzOwXeFYZiDJU4P4xW0Co0FbStM7jMTVLLZX3Ywig=s900-c-k-c0x00ffffff-no-rj) |
| 117 | RMK / Riigimets — Saaremaa | [Image](https://yt3.googleusercontent.com/ytc/AIdro_mki8jxiVqfRiUUNYbMVH9gdcm9DG3FCGRXG7UoDyq8CXo=s900-c-k-c0x00ffffff-no-rj) |
| 118 | Cornell Lab Bird Cams — Ontario | [Image](https://yt3.googleusercontent.com/qPy0OzUrRaIw6AKjzZpgrWjfe1sESn3WemgepVP-pZG_FyEAoq0sUDqDxIDejELgedIxr_5A=s900-c-k-c0x00ffffff-no-rj) |
| 119 | Explore Wolf & Bison Cams — Grasslands | [Image](https://yt3.googleusercontent.com/nk83tavYTKDZtqyMJvCcJ-GIGw6IWqTKI0-yAPoqesqDRIocAdGQS1Pm9pqLjGG_fcKZoeGubA=s900-c-k-c0x00ffffff-no-rj) |

The NamibiaCam icon identifies the operator across 111–114. Guide descriptions retain the specific location and camera credits. All new channel icons were verified in generated XMLTV and M3U metadata; Plex display verification remains a deployment check. Missing values continue to use the existing Doodah default. An unreachable remote logo does not automatically fall back.

## Pacific channel additions — December 17, 2026

Existing operator-hosted HTTPS artwork; no new bundled image files.

| Channel | Camera / artwork owner | HTTPS image |
| --- | --- | --- |
| 120 | Royal Albatross - New Zealand | [Image](https://yt3.googleusercontent.com/qPy0OzUrRaIw6AKjzZpgrWjfe1sESn3WemgepVP-pZG_FyEAoq0sUDqDxIDejELgedIxr_5A=s900-c-k-c0x00ffffff-no-rj) |
| 121 | Hokkaido Birds and Squirrels | [Image](https://yt3.googleusercontent.com/Wd5pkwDoNsBKLFK7LtbkwMJfUu7zflU1cYP2rFsNdlgqqayegKkrkimOm4sZe0hXKebmrAd6Zg=s900-c-k-c0x00ffffff-no-rj) |
| 122 | Watarrka Outback Waterhole | [Image](https://yt3.googleusercontent.com/6o8t09lk-iNwQg6kYsqk85Xxp5J3INNJFdItRBVs-ZBZulXBFAGaMmOS8HNZp2lUFRDNVoNCdg=s900-c-k-c0x00ffffff-no-rj) |
| 123 | Orange Peregrine Falcons | [Image](https://yt3.googleusercontent.com/uzOhvTsy0zlfFRqjcXK-Cp8HsYZDj0cXYWyZJX97vIwawgbDvV5g02m3nU_cTMhYxFOQI9bQ1A=s900-c-k-c0x00ffffff-no-rj) |

Royal Cam uses the existing Cornell Lab channel icon. Hokkaido, Watarrka, and FalconCam use their official YouTube channel artwork, inspected and downloaded successfully over HTTPS. All four feeds passed Doodah resolution, video-frame decoding, and separate AAC audio-segment retrieval. All four use local camera time zones in the guide.

Watarrka uses its official channel `/live` URL because broadcasts restart every eight hours; the existing YouTube resolver successfully selected the current live broadcast. A viewer already watching during a broadcast restart may need to retune.

Jigokudani snow monkeys are not configured: the official viewer uses an open/image/close JPEG session rather than an HLS or MJPEG stream, and its official YouTube channel has no active livestream. Supporting this camera requires an additional session-aware image adapter and video conversion; it cannot be added through configuration alone.
