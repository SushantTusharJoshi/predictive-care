"""The app's one set of risk bands for a calibrated probability: the patient page (services/narratives.risk_label),
the approvals queue (services/approvals.risk_band) and the care-team alerts (services/care_alerts.assess) all read
them from here. frontend/lib/risk.ts levelFor() mirrors them for the patient list.

    high       above 0.7
    moderate   above 0.4
    low        otherwise
"""
HIGH_BAND, MODERATE_BAND = 0.7, 0.4


def band_for(probability: float) -> str:
    """high, moderate or low for a calibrated probability."""
    p = float(probability)
    return "high" if p > HIGH_BAND else ("moderate" if p > MODERATE_BAND else "low")
