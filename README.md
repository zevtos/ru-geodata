# ru-geodata

Automated, validated Xray `geosite.dat` and `geoip.dat` builds combining curated Russian routing lists from:

- [`hydraponique/roscomvpn-geosite`](https://github.com/hydraponique/roscomvpn-geosite)
- [`hydraponique/roscomvpn-geoip`](https://github.com/hydraponique/roscomvpn-geoip)
- [`runetfreedom/russia-v2ray-rules-dat`](https://github.com/runetfreedom/russia-v2ray-rules-dat)

## Guarantees

- Every required tag is validated to exist and be non-empty before publication; broken upstream builds are rejected.
- `ru-blocked` keeps only blocked domains that overlap with direct routing rules, keeping `geosite.dat` compact (~0.5 MB instead of ~75 MB).
- Releases are content-addressed (`sha256(geosite.dat + \0 + geoip.dat)[:16]`) and immutable.
- Each release publishes `geosite.dat`, `geoip.dat`, and `manifest.json`.
