"""One coherent Gaussian contrast target, with no second shrinkage toward elites."""
import numpy as np
Z = 1.6448536269514722


def lower_score(mean_contrast, variance):
    variance = np.asarray(variance)
    if np.any(variance < 0):
        raise ValueError('Contrast variance cannot be negative')
    return 2000.+np.asarray(mean_contrast)-Z*np.sqrt(variance)


def breadth_ablation(mean_contrast, variance, breadth):
    """Reproduce the old equation on the identical candidate posterior only."""
    breadth = np.asarray(breadth)
    if np.any(breadth < 0):
        raise ValueError('Negative opponent breadth')
    return lower_score(breadth/(breadth+4.)*np.asarray(mean_contrast), variance)
