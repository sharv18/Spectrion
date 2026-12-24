id: frequency-resolution
title: Frequency resolution and record length
source: Oppenheim, A. V., & Schafer, R. W. (2010). Discrete-Time Signal Processing (3rd ed.). Pearson.
triggers: peak_frequency_hz, periodicity_hz
---
The bin spacing of a DFT is the sampling rate divided by the number of samples, so resolving two close frequencies needs a long enough record. Two tones closer than roughly the main-lobe width of the window merge into one peak. Short recordings therefore give coarse frequency estimates.
