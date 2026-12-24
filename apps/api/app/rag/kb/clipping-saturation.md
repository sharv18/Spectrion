id: clipping-saturation
title: Clipping and saturation
source: Oppenheim, A. V., & Schafer, R. W. (2010). Discrete-Time Signal Processing (3rd ed.). Pearson.
triggers: possible_clipping
---
When the input exceeds the converter's range, samples flatten at the limit. Clipping adds harmonic distortion that is not in the original signal and understates peak and RMS values. A signal showing many samples at the same extreme value should be re-acquired at lower gain before drawing conclusions from its spectrum or amplitudes.
