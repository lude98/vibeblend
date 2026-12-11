"""Cycles GPU backend: VIBEBLEND_BLENDER=... python -m unittest tests.test_gpu -v"""
import unittest

from tests._blender import PKG, BlenderCase

GPU = PKG + "gpu = sys.modules[P.__name__ + '.gpu']\n"
BACKENDS = {"OPTIX", "CUDA", "HIP", "ONEAPI", "METAL", "CPU"}


class Gpu(BlenderCase):
    def test_gpu_setup_enables_backend(self):
        b = self.val("gpu.setup()", GPU)
        self.assertIn(b, BACKENDS)
        if b != "CPU":
            prefs = "bpy.context.preferences.addons['cycles'].preferences"
            self.assertEqual(self.val(f"{prefs}.compute_device_type", GPU + "import bpy"), b)
            used = self.val(f"[d.type for d in {prefs}.devices if d.use]", GPU + "import bpy")
            self.assertIn(b, used)

    def test_engine_gpu_sets_device(self):
        b = self.val("gpu.setup()", GPU)
        dev = self.val("bpy.context.scene.cycles.device", "import bpy\nvb.engine('CYCLES', gpu=True)")
        self.assertEqual(dev, "CPU" if b == "CPU" else "GPU")


class GpuOff(BlenderCase):
    ENV = {"VIBEBLEND_GPU": "0"}

    def test_env_off(self):
        self.assertEqual(self.val("gpu.setup(force=True)", GPU), "CPU")
        dev = self.val("bpy.context.scene.cycles.device", "import bpy\nvb.engine('CYCLES', gpu=True)")
        self.assertEqual(dev, "CPU")


if __name__ == "__main__":
    unittest.main()
