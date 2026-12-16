# Second checker note (pack-side only)

Tenet (keithadler/tenet v0.11.5, commit `1a26c998d27215efaa766ec1487d8dd145beac9d`; MIT OR Apache-2.0; https://github.com/keithadler/tenet) is an independent Lean 4 kernel re-checker written in .NET. It is an optional second check, advisory only; its exit status is reported, never fed to the gate, clocks or receipts.

**Scope.** The check applies to Lean artifacts cited by neighbors, for example neighbor 167 (Lean repository github.com/flengyel/CategoricalEssentialIncompleteness, commit 707e2324) and technical neighbor 168 (technical-neighbors.md; artifact github.com/yasirmahmud/lean-hw-trust, tag v0.1.0), and is run on a local copy of the artifact. It is not paired with the coherence_pump kernel.

**Command and exit status, as documented by `tenet --help` at v0.11.5.**

```
tenet check <project dir> [options]     check every module of a built Lake project (.lake/build/lib/lean)
tenet check <Module.olean>... [options] check compiled modules in place (imports are memory-mapped and
                                         decoded on demand; --all checks the whole import closure)
--fail-on-axiom NAME on check exits non-zero if anything rests on that axiom (e.g. sorryAx)

exit status: 0 all declarations checked, 1 some failed, 2 usage or file error,
             3 the export is truncated or malformed (declarations before the problem were checked),
             4 declined: nothing was found wrong, but the file asks this checker to trust
               something it will not, such as the output of compiled code
```

`--report <file.json>` writes the outcome (counts, failures, slow declarations) as JSON. That JSON stays a local artifact: no fields from it go into `mbcad.receipt.v0`.

Exits 1, 3 and 4 report the declarations or trust requests it would not accept; these are recorded in a local run log, not hidden. Recording what the checker declines, instead of dropping it, follows residual-control packing.

**Negative corpus.** Tenet's own suite: 12 invalid-export files, 11 rejected (exit 1) and 1 declined (exit 4, the compiled-code case). This describes Tenet's suite, not a procedure of ours.

**Reading.** The project describes its result as agreement with Lean's kernel algorithm, not a soundness proof. A zero-failure run is read the same way here.

Pack-side only. No kernel write, no schema fork, nothing runs in harness/. Agreement, not soundness.
