# Release checklist

The CI workflow runs tests and local image builds only. The separate [container workflow](.github/workflows/container.yml) only publishes when a maintainer manually runs it on an approved version tag. It pushes a versioned image and checks the resulting digest on both architectures. Verify package visibility and anonymous pulls separately.

1. Check the entire candidate history, package contents, image layers and documentation for credentials, personal list data, internal infrastructure and unlicensed material. Confirm the current TMDB terms and attribution requirements.
2. Run the README quick start from a clean checkout. Require green native amd64 and arm64 checks. Run the offline suite with no credentials. Check the exported movie IDs and order with Kometa's `text_file` builder.
3. With explicit permission, test only dedicated disposable lists. Confirm private ownership checks, a public v3/v4 readback, an ordered multi-batch write, an unchanged second run and a blocked reorder. Check the printed collection in Kometa before recommending it. Record any limitations without including private identifiers.
4. Confirm the candidate version `0.1.0rc1` and [social preview](.github/images/social-preview.png). After release approval, date the changelog and tag the reviewed commit `v0.1.0-rc.1`. Build the multi-platform GHCR image from that exact tag. Check both platforms by digest and test anonymous pulls before publishing release notes.
5. For `v0.1.0`, update the package version, repeat the checks and reference the verified image digest in the release notes. Keep the earlier digest available for rollback. Back up state before changing versions.

## Offline package checks

From a clean checkout, build with `python -m build` in an environment with the Python build frontend installed. Inspect `tar -tvzf dist/*.tar.gz` for unexpected files and personal owner or group names. Review the wheel with `python -m zipfile -l dist/*.whl`. Extract the source archive, run its tests and try the quick start. Install each package in a fresh environment and run `kometa-lists demo` outside the checkout. The wheel includes the CLI and the bundled JSON examples.

On macOS, create and check the package hashes with the following command.

```sh
(cd dist && shasum -a 256 *.whl *.tar.gz > SHA256SUMS && shasum -a 256 -c SHA256SUMS)
```
