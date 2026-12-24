id: robust-outliers
title: Robust outlier detection with median and MAD
source: Iglewicz, B., & Hoaglin, D. C. (1993). How to Detect and Handle Outliers. ASQC Quality Press.
triggers: outlier_count
---
Scoring samples by distance from the median in units of the median absolute deviation is not distorted by the outliers themselves, unlike mean and standard deviation. The cut-off is a convention: Iglewicz and Hoaglin suggest 3.5 for the modified z-score, and this tool uses a stricter fixed threshold. A flagged sample is a candidate for inspection, not proof of a fault, and genuine signal peaks can be flagged in strongly non-Gaussian data.
