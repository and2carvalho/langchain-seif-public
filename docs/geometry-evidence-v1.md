# Geometry evidence records

`seif.geometry-evidence.v1` is an experimental, schema-checked record format for
pre-registrations and observations. It is not an accepted protocol contract and
is not consumed by the authorization path.

A preregistration names a workload, baseline and candidate, requires paired
same-input comparison, snapshots/digests, and separate fidelity, quality and
cost metrics. An observation links to the preregistration digest and identifies
the metric and variant. Estimated values declare method/version, normalization,
input transformation, sample count, seed, standard error (nullable when unknown),
and a work limit. Inputs marked synthetic must set `fixture: true`.

The four epistemic classes are `mathematical_result`, `lab_hypothesis`,
`engineering_analogy`, and `experimental_observation`. The closed record schema
rejects unrecognized fields such as `grant`; this is a serialization guard and
does not replace the product's authorization checks. The artifact does not
promote defaults and supplies no evidence about tokens, semantic quality,
search, GPU cost, or any workload not actually measured.

“Infinite dimensions” is recorded only as an engineering analogy for a
potentially growing set of dimensions in a monotone intersection. High-dimensional
mean width remains a separate estimate over finite inputs using Gaussian
directions; no infinite-dimensional operator or access decision is implied.
