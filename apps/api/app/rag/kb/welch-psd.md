id: welch-psd
title: Welch power spectral density
source: Welch, P. D. (1967). The use of fast Fourier transform for the estimation of power spectra. IEEE Transactions on Audio and Electroacoustics, 15(2), 70-73.
triggers: peak_to_median_psd_db, spectral_flatness, spectral_centroid_hz
---
Welch's method averages the spectra of overlapping windowed segments. Averaging lowers the variance of the estimate, while shorter segments give coarser frequency resolution. The result is a power spectral density (signal units squared per hertz), which suits broadband and noise-like content; the amplitude spectrum suits tones.
