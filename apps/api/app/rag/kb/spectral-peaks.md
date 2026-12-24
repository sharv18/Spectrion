id: spectral-peaks
title: Reading spectral peaks
source: Harris, F. J. (1978). On the use of windows for harmonic analysis with the discrete Fourier transform. Proceedings of the IEEE, 66(1), 51-83.
triggers: peak_frequency_hz, peak_amplitude, peak_to_median_psd_db
---
A narrow peak in an amplitude spectrum indicates energy concentrated at one frequency, typical of a steady sinusoidal or periodic source. Between bins, a windowed DFT under-reads the true amplitude (scalloping loss, up to about 1.4 dB for a Hann window), so the peak amplitude is a lower bound. Frequency can be refined below the bin spacing by interpolating around the peak. A peak is only meaningful if it stands clearly above the surrounding spectrum.
