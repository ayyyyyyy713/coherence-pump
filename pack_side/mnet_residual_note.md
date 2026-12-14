# Mnet residual note (pack-side only)

Pure face-refinement residual from the Mnet / Mnetv1 Goldberg kernel (github.com/vsavytsk1/Mnet at 7add144; github.com/vsavytsk1/Mnetv1 at 8a93fe4). "Face" here is a polyhedron face of the mesh, not a kernel face.

Input: a Goldberg face.  
Output: refined face + invariant check (P=12, χ=2).

The residual is the invariant suite. It is read as a standalone invariant record, not an `mbcad.receipt.v0` receipt, so a pack-side auditor can read the topology constraint without importing the mesh, the Unity port, or any adjacency matrix.

No term from this residual enters \(\dot{E}\). Schema remains `mbcad.receipt.v0`.
