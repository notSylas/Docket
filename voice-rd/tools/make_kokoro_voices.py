"""Pack onnx-community per-voice .bin files into the voices.npz that kokoro-onnx expects."""
import numpy as np, glob, os, sys
d = sys.argv[1]
v = {os.path.basename(p)[:-4]: np.fromfile(p, dtype=np.float32).reshape(-1, 1, 256) for p in glob.glob(d + "/*.bin")}
np.savez(d + "/voices.npz", **v); print(sorted(v))
