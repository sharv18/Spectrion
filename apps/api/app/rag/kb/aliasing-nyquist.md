id: aliasing-nyquist
title: Sampling rate and aliasing
source: Oppenheim, A. V., & Schafer, R. W. (2010). Discrete-Time Signal Processing (3rd ed.). Pearson.
triggers: peak_frequency_hz, no_sample_rate, non_uniform_sampling
---
Only frequencies below half the sampling rate (the Nyquist frequency) can be represented. Energy above it that was not removed before sampling folds back into the band as an alias, so a peak can sit at a frequency the source does not produce. Frequency analysis also assumes uniform sampling: with an unknown or uneven sampling interval, frequencies cannot be stated reliably.
