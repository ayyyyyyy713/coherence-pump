#!/usr/bin/env python3
"""136 harness, first slice (measurement of the pvsnp-lean solver on generated instances).
Generators: (1) perturbed hidden-parity suffix, (2) uniform random 3-SAT near ratio 4.26,
(3) MOD3-Tseitin on a random 3-regular bipartite graph (expansion NOT verified).
Ledger: per instance, python-DPLL oracle verdict, solver verdict, fallback charge, detectors, ms.
Fallback charge = Unrestricted.decideBranchCounted's second component (reserved clause-list scans),
NOT a node count. 0 means a pre-branch/frontier exit; >0 means the exact branching fallback ran."""
import os
import random, subprocess, csv, sys, itertools, pathlib, time
HERE = pathlib.Path(__file__).resolve().parent
INST = HERE / "instances"
DRIVER = pathlib.Path(os.environ.get("LEDGER_DRIVER", "../pvsnp-lean/.lake/build/bin/ledger-driver"))
SEED = 136

# hiddenParityCore from GuardedPooling/Unrestricted.lean (var i -> DIMACS base+i+1; True=positive)
CORE = [[(0,0),(1,1),(6,1)],[(0,1),(1,0),(6,1)],[(0,1),(1,1),(6,0)],[(0,0),(1,0),(6,0)],
 [(1,0),(2,1),(6,1)],[(1,1),(2,0),(6,1)],[(1,1),(2,1),(6,0)],[(1,0),(2,0),(6,0)],
 [(2,0),(3,1),(6,1)],[(2,1),(3,0),(6,1)],[(2,1),(3,1),(6,0)],[(2,0),(3,0),(6,0)],
 [(3,0),(4,1),(6,1)],[(3,1),(4,0),(6,1)],[(3,1),(4,1),(6,0)],[(3,0),(4,0),(6,0)],
 [(4,0),(5,1),(6,1)],[(4,1),(5,0),(6,1)],[(4,1),(5,1),(6,0)],[(4,0),(5,0),(6,0)],
 [(5,1),(0,1),(6,1)],[(5,0),(0,0),(6,1)],[(5,0),(0,1),(6,0)],[(5,1),(0,0),(7,1)],
 [(7,0),(6,0),(8,1)],[(7,0),(6,0),(8,0)]]
assert len(CORE) == 26

def tail(base):
    return [[(base+v+1) if s else -(base+v+1) for v, s in row] for row in CORE]

def rand3(rng, n, m, lo=1):
    rows, seen = [], set()
    while len(rows) < m:
        vs = rng.sample(range(lo, lo+n), 3)
        row = [v*rng.choice((-1,1)) for v in vs]
        k = tuple(sorted(row))
        if k not in seen:
            seen.add(k); rows.append(row)
    return rows

def dpll(clauses):
    cl = [tuple(c) for c in clauses]
    def solve(cl):
        while True:
            unit = next((c[0] for c in cl if len(c) == 1), None)
            if unit is None: break
            cl = simp(cl, unit)
            if cl is None: return False
        if not cl: return True
        lit = cl[0][0]
        for l in (lit, -lit):
            r = simp(cl, l)
            if r is not None and solve(r): return True
        return False
    def simp(cl, lit):
        out = []
        for c in cl:
            if lit in c: continue
            if -lit in c:
                c = tuple(x for x in c if x != -lit)
                if not c: return None
            out.append(c)
        return out
    sys.setrecursionlimit(10000)
    return solve(cl)

def gen_suffix(rng):
    out = []
    for npre in (20, 30, 40):
        for overlap in (0, 4):
            pre = rand3(rng, npre, round(4.26*npre))
            base = npre - overlap
            t = tail(base)
            out.append((f"suffix-intact-n{npre}-ov{overlap}", "suffix/intact", pre + t))
            for k in range(2):
                t2 = [r[:] for r in t]; i = rng.randrange(26); j = rng.randrange(3); t2[i][j] = -t2[i][j]
                out.append((f"suffix-flip-n{npre}-ov{overlap}-{k}", "suffix/flip-literal", pre + t2))
                t3 = [r[:] for r in t]; del t3[rng.randrange(26)]
                out.append((f"suffix-drop-n{npre}-ov{overlap}-{k}", "suffix/drop-clause", pre + t3))
                t4 = [r[:] for r in t]; i = rng.randrange(26); j = rng.randrange(3)
                nv = base + 10 + k; t4[i][j] = nv if t4[i][j] > 0 else -nv
                out.append((f"suffix-rename-n{npre}-ov{overlap}-{k}", "suffix/rename-to-fresh", pre + t4))
            # tail moved off the end (one prefix clause after tail)
            body = pre[:]; last = body.pop(); out.append((f"suffix-notlast-n{npre}-ov{overlap}", "suffix/not-at-end", body + t + [last]))
    return out

def gen_random(rng):
    out = []
    for n in (20, 30, 40, 50, 60):
        for s in range(5):
            out.append((f"rand3sat-n{n}-s{s}", "random3sat/4.26", rand3(rng, n, round(4.26*n))))
    return out

def bip_cubic(rng, N):
    while True:
        edges = set(); ok = True
        for _ in range(3):
            p = list(range(N)); rng.shuffle(p)
            for u, v in enumerate(p):
                if (u, v) in edges: ok = False
                edges.add((u, v))
        if ok and len(edges) == 3*N: return sorted(edges)

def gen_tseitin(rng):
    out = []
    for N in (6, 8, 10, 12):
        for s in range(3):
            edges = bip_cubic(rng, N)
            ev = {e: i+1 for i, e in enumerate(edges)}
            inc_l = [[ev[e] for e in edges if e[0] == u] for u in range(N)]
            inc_r = [[ev[e] for e in edges if e[1] == v] for v in range(N)]
            for mode in ("balanced", "unbalanced"):
                cl = [rng.randrange(3) for _ in range(2*N)]
                cl[N-1] = (-sum(cl[:N-1])) % 3; cl[2*N-1] = (-sum(cl[N:2*N-1])) % 3   # both sides sum 0 mod 3
                if mode == "unbalanced": cl[0] = (cl[0] + 1) % 3; cl[1] = (cl[1] + 0) % 3
                cnf = []
                for vs, c in zip(inc_l + inc_r, cl):
                    a, b, d = vs
                    if c == 0: cnf += [[-a, b], [-b, a], [-b, d], [-d, b]]
                    elif c == 1: cnf += [[a, b, d], [-a, -b], [-a, -d], [-b, -d]]
                    else: cnf += [[-a, -b, -d], [a, b], [a, d], [b, d]]
                out.append((f"tseitin3-N{N}-s{s}-{mode}", f"mod3-tseitin/{mode}", cnf))
    return out

def write(name, cnf):
    nv = max(abs(l) for r in cnf for l in r)
    p = INST / f"{name}.cnf"
    p.write_text(f"p cnf {nv} {len(cnf)}\n" + "".join(" ".join(map(str, r)) + " 0\n" for r in cnf))
    return p, nv

def main():
    INST.mkdir(exist_ok=True)
    rng = random.Random(SEED)
    items = gen_suffix(rng) + gen_random(rng) + gen_tseitin(rng)
    rows = []
    for name, fam, cnf in items:
        p, nv = write(name, cnf)
        oracle = "SAT" if dpll(cnf) else "UNSAT"
        t = time.time()
        try:
            r = subprocess.run([str(DRIVER), str(p)], capture_output=True, text=True, timeout=300)
            f = r.stdout.strip().split("|")
            verdict, charge, det, ms = f[1], int(f[2]), f[3:8], int(f[8])
            status = "ok"
        except Exception as e:
            verdict, charge, det, ms, status = "", -1, ["","","","",""], -1, f"timeout/err:{type(e).__name__}"
        rows.append(dict(instance=name, family=fam, vars=nv, clauses=len(cnf), oracle=oracle, solver=verdict,
            agree=int(verdict == oracle), path=("polynomial/pre-branch" if charge == 0 else "exponential-fallback") if charge >= 0 else "none",
            fallback_charge=charge, det_binary=det[0], det_local=det[1], det_pair=det[2], det_affine=det[3], det_resolution=det[4],
            solver_ms=ms, status=status))
        print(name, oracle, verdict, charge, ms, flush=True)
    with open(HERE / "ledger.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

if __name__ == "__main__":
    main()
