# Extension Builder Action

Build, verify and publish ALCOMD v1 extensions and their independent installation sources. [Developer guides](https://github.com/ALCOMD/Extension-Template-Docs) · [Package template](https://github.com/ALCOMD/Template-Extension-Package) · [Directory template](https://github.com/ALCOMD/Template-Extension-Listing)

## Interfaces

- `build-listing.yml` reads the caller's `source.json` and produces a Pages artifact. The caller deploys it when `ready` is true. A scheduled check compares the generated site fingerprint with the deployed one. A manual run always rebuilds. A site listing only its own repository waits for the first published release. An incomplete published release still fails validation.
- `release-extension.yml` packages `extension/` or accepts the name of a three-file artifact from an earlier job in the same run via `artifact`. Verification checks the manifest, archive, hashes and changelog before the tag-only publish job. Manual runs stop after verification.
- The workflows check out their own revision using the GitHub.com reusable workflow context. Use a reviewed commit SHA for package publishing. To prepare the Package template from a local development checkout, run `python tools/pin_template.py ../Template-Extension-Package FULL_BUILDER_SHA` after signing and reviewing that Builder commit.

## Local checks

Use Python 3.11 or later and Node.js 24. Run from this repository.

```sh
python -B -m unittest discover -s tests
npm ci --ignore-scripts --no-fund --no-audit
node --test tests/material-theme.test.mjs
python -B demos/build.py dist/demo
python -B tools/build_listing.py --config dist/demo/source.json --catalog dist/demo/assets.json --output dist/site
node tools/build-material.mjs dist/site
```

The fixtures exercise multiple independent sources without contacting a release server. See [browser CI](.github/workflows/verify.yml) for Chromium checks. The top-level JSON is display metadata. Only each extension's own source URL is installable.

## License

Choose either the [MIT License](LICENSE-MIT) or the [Apache License 2.0](LICENSE-APACHE) (`MIT OR Apache-2.0`). The generated site includes distribution notices for bundled dependencies.
