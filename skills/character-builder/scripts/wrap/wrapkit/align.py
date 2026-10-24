"""Similarity ICP: the base's welded skin onto the target's skin (rig frames)."""
import numpy as np

from .ws import LABELS


def _pcd(V, F, n):
    import open3d as o3d
    m = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(V), o3d.utility.Vector3iVector(F.astype(np.int32)))
    m.compute_triangle_normals()
    return m.sample_points_uniformly(int(n), use_triangle_normal=True)


def similarity_icp(base, T, labels, ws):
    import open3d as o3d
    tgt_f = np.flatnonzero(np.isin(labels, [LABELS["skin"], LABELS["feature"], LABELS["paint"]]))
    n_s, n_t = ws.param("icp_samples")
    src, dst = _pcd(base.S_V, base.S_F, n_s), _pcd(T.V, T.F[tgt_f], n_t)
    d0 = np.asarray(src.compute_point_cloud_distance(dst))
    est = o3d.pipelines.registration.TransformationEstimationPointToPoint(with_scaling=True)
    Tm = np.eye(4)
    log = []
    for thr in np.asarray(ws.param("icp_thresholds_mm")) / 1000:
        r = o3d.pipelines.registration.registration_icp(src, dst, thr, Tm, est,
                                                        o3d.pipelines.registration.ICPConvergenceCriteria(max_iteration=60))
        Tm = np.asarray(r.transformation)
        log.append({"threshold_mm": round(float(thr) * 1000, 1), "fitness": round(float(r.fitness), 3),
                    "rmse_mm": round(float(r.inlier_rmse) * 1000, 2)})
    src.transform(Tm)
    d1 = np.asarray(src.compute_point_cloud_distance(dst))
    info = {"before_mm_p50_p90": np.round(np.percentile(d0, [50, 90]) * 1000, 1).tolist(),
            "after_mm_p50_p90_p99": np.round(np.percentile(d1, [50, 90, 99]) * 1000, 1).tolist(),
            "scale": round(float(np.cbrt(np.linalg.det(Tm[:3, :3]))), 4), "icp": log}
    return Tm, info


def apply(Tm, X):
    return X @ Tm[:3, :3].T + Tm[:3, 3]
