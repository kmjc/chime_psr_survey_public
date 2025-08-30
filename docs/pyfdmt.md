I made a few small changes to `pyfdmt` to make it work with the pipeline. The main two are to make it match definitions used elsewhere for the maximum DM trial it outputs, and to add padding to the transform (so you can combine dedispersed chunks easily).

I do have my edits in a private repo on github. I don't want to publish it, since pyfdmt is on bitbucket rather than github and I don't want to publish someone else's code on github under my name.

This is the git diff relative to the latest commit by Vincent Morello in his bitbucket repo (on 2019-11-19 https://bitbucket.org/vmorello/pyfdmt/commits/07a33954a33f009d5d71bad57ab72da4396aca6c)) which contains all the info about the edits I made 

```
diff --git a/README.md b/README.md
index 9676f78..50f3904 100644
--- a/README.md
+++ b/README.md
@@ -1,3 +1,5 @@
+The is Vincent Morello's implementaion of pyfdmt (https://bitbucket.org/vmorello/pyfdmt/src/master/) with some minor tweaks
+
 # pyfdmt
 
 A pure python implementation of the Fast DM Transform algorithm as first published in [Zackay & Ofek 2014](https://arxiv.org/abs/1411.5373)
diff --git a/pyfdmt/core.py b/pyfdmt/core.py
index 446fc10..e875620 100644
--- a/pyfdmt/core.py
+++ b/pyfdmt/core.py
@@ -9,6 +9,7 @@ KDM = 1.0 / 2.41e-4
 
 class InputBlock(object):
     """ Wraps a frequency-time 2D array """
+    __slots__ = ["_data", "_fch1", "_fchn", "_tsamp"]
     def __init__(self, data, fch1, fchn, tsamp):
         try:
             self._data = np.asarray(data, dtype=np.float32)
@@ -24,6 +25,11 @@ class InputBlock(object):
         self._fchn = float(fchn)
         self._tsamp = float(tsamp)
 
+    def frontpad(self, ymax):
+        """Front pad the data to avoid np.roll wrapping and allowing for processing in chunks"""
+        padding = np.zeros((self.nchans, ymax), dtype=self._data.dtype)
+        self._data = np.concatenate([padding, self._data], axis=1)
+
     @property
     def data(self):
         return self._data
@@ -100,6 +106,7 @@ class InputBlock(object):
 
 class OutputBlock(object):
     """ Wraps a DM-time 2D array """
+    __slots__ = ["_input_block", "_data", "_ymin", "_ymax"]
     def __init__(self, input_block, ymin, ymax):
         ib = input_block
         ntrials = ymax - ymin + 1
@@ -179,7 +186,7 @@ class OutputBlock(object):
         return str(self)
 
 
-def transform(data, fch1, fchn, tsamp, dm_min, dm_max):
+def transform(data, fch1, fchn, tsamp, dm_min, dm_max, frontpad=True):
     """
     Compute the fast DM transform of a data block for the specified DM range
 
@@ -198,6 +205,8 @@ def transform(data, fch1, fchn, tsamp, dm_min, dm_max):
         Minimum trial DM
     dm_max: float
         Maximum trial DM
+    frontpad: bool
+        Add padding to start of data to avoid wraps
 
     Returns
     -------
@@ -213,7 +222,12 @@ def transform(data, fch1, fchn, tsamp, dm_min, dm_max):
 
     # Convert DMs to delays in samples
     ymin = int(dm_min / block.dm_step)
-    ymax = int(np.ceil(dm_max / block.dm_step))
+    ymax = int(np.round(dm_max / block.dm_step))  #int(np.ceil(dm_max / block.dm_step))
+
+    # Add frontpadding if desired
+    if frontpad:
+        block.frontpad(ymax)
+
     return _transform_recursive(block, ymin, ymax)

```


This step could definitely be faster, and if you want to experiment I did run across a Julia implementation of pyfdmt https://github.com/kiranshila/FastDMTransform.jl
