id: spectral-leakage
title: Leakage and window choice
source: Harris, F. J. (1978). On the use of windows for harmonic analysis with the discrete Fourier transform. Proceedings of the IEEE, 66(1), 51-83.
triggers: peak_frequency_hz, spectral_flatness
---
Analysing a finite record is equivalent to multiplying the signal by a window, which spreads each tone into side lobes (leakage). Tapered windows such as Hann reduce side lobes at the cost of a wider main lobe. Weak components close to a strong tone can be hidden by leakage, so the absence of a small peak next to a large one is not proof it is not there.
