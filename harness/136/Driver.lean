import GuardedPooling.Dimacs
import GuardedPooling.BinaryConflict
import GuardedPooling.Unrestricted
open GuardedPooling

/-- Ledger driver (harness-side; does not modify pvsnp-lean). For each DIMACS path:
    path|verdict|fallback_charge|binary|local|pair|affine|resolution|ms
    Uses the repo's public `Unrestricted.decideBranchCounted` (verdict, fallback charge). -/
def b (x : Bool) : String := if x then "1" else "0"

def one (path : String) : IO Unit := do
  let input ← IO.FS.readFile path
  match Dimacs.parseDimacs input with
  | .error msg => IO.println s!"{path}|ERROR {msg}"
  | .ok f =>
    let t0 ← IO.monoMsNow
    let g := Unrestricted.eliminatePure f
    let r := Unrestricted.decideBranchCounted input.utf8ByteSize f
    let v := (if r.1 then "SAT" else "UNSAT")
    let t1 ← IO.monoMsNow
    let d1 := BinaryConflict.detects g
    let d2 := Unrestricted.hasLocalConflict g
    let d3 := Unrestricted.hasPairConflict g
    let d4 := Unrestricted.hasAffineConflict g
    let d5 := Unrestricted.hasResolutionConflict g
    IO.println s!"{path}|{v}|{r.2}|{b d1}|{b d2}|{b d3}|{b d4}|{b d5}|{t1 - t0}"

def main (args : List String) : IO UInt32 := do
  for p in args do one p
  pure 0
