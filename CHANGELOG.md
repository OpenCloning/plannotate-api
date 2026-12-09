# Changelog

## [1.0.1](https://github.com/OpenCloning/plannotate-api/compare/v1.0.0...v1.0.1) (2026-12-09)


### Bug Fixes

* add the libraries of NCBI's arm64 blastn to the image ([#9](https://github.com/OpenCloning/plannotate-api/issues/9)) ([667720c](https://github.com/OpenCloning/plannotate-api/commit/667720c7a3f350b484e6adf22a2bda524352b114))

## 1.0.0 (2026-12-09)


### Features

* Docker image for arm64 (Apple Silicon) as well as amd64 ([23dcc59](https://github.com/OpenCloning/plannotate-api/commit/23dcc59e2b6ec0a928284c43a03dc37e4d6af7c2))
* limit the request size and the number of waiting requests ([ecbfe1d](https://github.com/OpenCloning/plannotate-api/commit/ecbfe1dcee5842d4d0ecc89c31e381efe5391893))
* pLannotate web API, released as a Docker image with release-please ([ef8e7c9](https://github.com/OpenCloning/plannotate-api/commit/ef8e7c9233683f96182cd92d8e6ecab925591b8c))
* serve with gunicorn and log JSON, as OpenCloning ([001ce64](https://github.com/OpenCloning/plannotate-api/commit/001ce64496efd0b37a15d3110c413ae9a2b4da0a)), closes [#5](https://github.com/OpenCloning/plannotate-api/issues/5)
* stop the annotation when the client disconnects ([e419986](https://github.com/OpenCloning/plannotate-api/commit/e4199861f604fb393c8aa9237d30b772b42b5f91))
