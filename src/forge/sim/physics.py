"""Physics of the simulated hard-turning line: pure functions, units in names.

Every value is an illustrative order of magnitude for finish hard turning of a
bearing-ring bore (hardened steel around 60 HRC, CBN insert). Nothing here is
calibrated on a real machine, and nothing is an NTN specification. The
equations are deliberately first order: the point is plausible, documented
behaviour (wear drift, thermal drift, chatter, chipping, sensor faults) that a
data pipeline and a decision policy can be tested against.

Notation: ``n`` part index on the current insert, ``VB`` flank wear in mm,
``HRC`` true hardness, ``T`` thermal contribution to the bore in µm.
"""

import math

import numpy as np

# ------------------------------------------------------------------ constants
# Module constants are physical assumptions not exposed in the scenario YAML.
# They are documented in docs/SIMULATOR.md.

BREAK_IN_VB_MM = 0.02  # extra wear reached during break-in (first parts)
BREAK_IN_PARTS = 15.0  # break-in time constant, parts
ACCELERATION_START = 0.6  # VB / VB_limit above which wear accelerates
ACCELERATION_GAIN = 3.0  # wear-rate gain at VB = VB_limit is 1 + 3 * 0.4² ≈ 1.5

BORE_NOISE_UM = 1.0  # part-to-part process scatter (σ)
DEFLECTION_UM_PER_HRC = -0.5  # harder lot -> more tool deflection -> smaller bore
CHIPPED_BORE_UM = -2.0  # chipped edge cuts less

NOSE_RADIUS_MM = 1.2  # insert nose radius r_ε
RA_WEAR_GAIN = 0.8  # Ra x (1 + 0.8 VB / VB_limit)
RA_CHATTER_UM = 0.3  # Ra added at full chatter severity
RA_CHIPPED_UM = 0.6  # Ra added by a chipped edge
RA_NOISE_UM = 0.02

ROUNDNESS_BASE_UM = 1.2
ROUNDNESS_WEAR_UM = 1.0  # added at VB = VB_limit
ROUNDNESS_CHIPPED_UM = 1.5
ROUNDNESS_NOISE_UM = 0.2

POWER_IDLE_W = 600.0  # spindle and drive losses
POWER_CUT_W = 900.0  # cutting power at 2000 tr/min, 0.10 mm/tr, VB = 0, 60 HRC
POWER_WEAR_GAIN = 0.6  # + 60 % cutting power at VB = VB_limit
POWER_HRC_GAIN = 0.03  # + 3 % cutting power per HRC above the mean
POWER_NOISE_W = 15.0

VIB_BASE_G = 0.05  # broadband acceleration RMS, new insert
VIB_WEAR_GAIN = 1.5  # RMS x (1 + 1.5 VB / VB_limit)
VIB_ROTATION_G = 0.02  # once-per-revolution component
VIB_CHATTER_G = 0.4  # chatter sine amplitude at full severity
VIB_CHIP_IMPULSE_G = 0.8  # impulse per revolution with a chipped edge
CHATTER_HRC_SLOPE = 0.1  # chatter index x (1 + 0.1 (HRC - HRC_threshold))
CHATTER_RAMP = 4.0  # severity = min(1, 4 (index - 1))

COOLANT_BASE_C = 20.0
COOLANT_THERMAL_C = 1.5  # coolant warms with the machine
COOLANT_FAULT_C = 4.0  # per unit of thermal_drift intensity
AMBIENT_MEAN_C = 19.0
AMBIENT_SWING_C = 2.0  # daily swing, peak at 15:00 local

# Acquisition: the line records the finishing pass only, not the whole cycle.
POWER_WINDOW_S = 1.0
VIB_WINDOW_S = 0.512
VIB_FULL_SCALE_G = 16.0
POWER_FULL_SCALE_W = 10_000.0
ADC_MAX = 32767  # int16 counts


# ------------------------------------------------------------------ wear


def wear_rate_factor(hrc: float, hrc_mean: float, hardness_sensitivity: float) -> float:
    """Hardness multiplier of the wear rate, dimensionless.

    ``h = (1 + s) ** (HRC - HRC_mean)``: with ``s = 0.05``, +5 % wear rate per
    HRC above the scenario mean. Harder steel wears CBN faster (Taylor's tool
    life drops with hardness).
    """
    return (1.0 + hardness_sensitivity) ** (hrc - hrc_mean)


def wear_increment_mm(
    vb_mm: float, n: int, rate_mm_per_cycle: float, hardness_factor: float, vb_limit_mm: float
) -> float:
    """Flank-wear growth for one part, mm.

    Three Taylor-like phases on one insert:

    * break-in: ``ΔVB_b = BREAK_IN_VB · (e^{-n/τ} − e^{-(n+1)/τ})``, τ = 15 parts;
    * steady wear: ``r · h`` per part, ``r`` the insert's rate, ``h`` hardness factor;
    * acceleration: ``× (1 + 3 · clip(VB/VB_lim − 0.6, 0, 0.4)²)``, capped at
      VB_lim so that an overrun insert wears fast but finitely.

    ISO 3685 uses VB = 0.3 mm as a usual end-of-life criterion for flank wear;
    ``vb_limit_mm`` takes that role here.
    """
    break_in = BREAK_IN_VB_MM * (
        math.exp(-n / BREAK_IN_PARTS) - math.exp(-(n + 1) / BREAK_IN_PARTS)
    )
    excess = min(1.0 - ACCELERATION_START, max(0.0, vb_mm / vb_limit_mm - ACCELERATION_START))
    acceleration = 1.0 + ACCELERATION_GAIN * excess**2
    return break_in + rate_mm_per_cycle * hardness_factor * acceleration


# ------------------------------------------------------------------ thermal


def thermal_update_um(thermal_um: float, target_um: float, dt_s: float, tau_min: float) -> float:
    """First-order thermal state after ``dt_s`` seconds, µm.

    ``T(t + Δt) = T∞ + (T(t) − T∞) · exp(−Δt / τ)``. While the spindle runs,
    ``T∞`` is the steady thermal growth (``amplitude_um``) and τ the warm-up
    constant; during a stop ``T∞ = 0`` and τ the cool-down constant. A positive
    ``T`` enlarges the bore at the start of a shift.
    """
    if dt_s <= 0:
        return thermal_um
    return target_um + (thermal_um - target_um) * math.exp(-dt_s / (60.0 * tau_min))


def coolant_temp_c(thermal_um: float, amplitude_um: float, coolant_fault: float) -> float:
    """Coolant temperature, °C: base + warm-up share + fault offset."""
    share = thermal_um / amplitude_um if amplitude_um else 0.0
    return COOLANT_BASE_C + COOLANT_THERMAL_C * share + COOLANT_FAULT_C * coolant_fault


def ambient_temp_c(local_hour: float) -> float:
    """Workshop temperature, °C: daily sine peaking at 15:00 local."""
    return AMBIENT_MEAN_C + AMBIENT_SWING_C * math.sin(2 * math.pi * (local_hour - 9.0) / 24.0)


# ------------------------------------------------------------------ chatter


def chatter_severity(
    vb_mm: float, hrc: float, vb_threshold_mm: float, hrc_threshold: float
) -> float:
    """Chatter severity in [0, 1].

    Index ``I = (VB / VB_c) · (1 + 0.1 (HRC − HRC_c))``: chatter starts when the
    product of wear and hardness crosses a stability limit (``I > 1``), and the
    severity ramps as ``min(1, 4 (I − 1))``. A worn insert on a soft lot, or a
    fresh insert on a very hard lot, stays stable.
    """
    index = (vb_mm / vb_threshold_mm) * (1.0 + CHATTER_HRC_SLOPE * (hrc - hrc_threshold))
    return float(min(1.0, max(0.0, CHATTER_RAMP * (index - 1.0))))


# ------------------------------------------------------------------ quality


def bore_dev_um(
    setpoint_offset_um: float,
    insert_offset_um: float,
    vb_mm: float,
    bore_um_per_mm: float,
    thermal_um: float,
    hrc: float,
    hrc_mean: float,
    chipped: bool,
    noise_um: float,
) -> float:
    """True bore deviation (measured − nominal), µm.

    ``Δd = offset + insert + k_VB · VB + T + k_HRC (HRC − HRC_mean) + chip + ε``,
    with ``k_VB = bore_um_per_mm`` (negative: a worn flank leaves more material in
    a bore), ``k_HRC = −0.5 µm/HRC`` (deflection) and ``ε`` the process scatter.
    """
    return (
        setpoint_offset_um
        + insert_offset_um
        + bore_um_per_mm * vb_mm
        + thermal_um
        + DEFLECTION_UM_PER_HRC * (hrc - hrc_mean)
        + (CHIPPED_BORE_UM if chipped else 0.0)
        + noise_um
    )


def ra_um(
    feed_mm_rev: float,
    vb_mm: float,
    vb_limit_mm: float,
    chatter: float,
    chipped: bool,
    noise: float,
) -> float:
    """Arithmetic roughness Ra, µm.

    Kinematic roughness ``Ra_th = f² / (32 r_ε)`` (f in mm/tr, r_ε = 1.2 mm,
    result converted to µm), degraded by wear, chatter and a chipped edge.
    """
    theoretical = feed_mm_rev**2 / (32.0 * NOSE_RADIUS_MM) * 1000.0
    value = theoretical * (1.0 + RA_WEAR_GAIN * vb_mm / vb_limit_mm)
    value += RA_CHATTER_UM * chatter + (RA_CHIPPED_UM if chipped else 0.0) + noise
    return max(0.01, value)


def roundness_um(
    vb_mm: float, vb_limit_mm: float, chatter: float, gain_um: float, chipped: bool, noise: float
) -> float:
    """Roundness error, µm: base + wear + chatter lobes + chipped edge."""
    value = ROUNDNESS_BASE_UM + ROUNDNESS_WEAR_UM * vb_mm / vb_limit_mm
    value += gain_um * chatter + (ROUNDNESS_CHIPPED_UM if chipped else 0.0) + noise
    return max(0.05, value)


# ------------------------------------------------------------------ signals


def spindle_power_w(
    spindle_speed_rpm: float,
    feed_mm_rev: float,
    vb_mm: float,
    vb_limit_mm: float,
    hrc: float,
    hrc_mean: float,
) -> float:
    """Mean spindle power during the finishing pass, W.

    ``P = P_idle + P_cut · (N/2000) · (f/0.10) · (1 + 0.6 VB/VB_lim) · (1 + 0.03 (HRC − HRC_mean))``:
    cutting power scales with material removal rate, wear (friction on the
    flank) and hardness (specific cutting force).
    """
    cut = POWER_CUT_W * (spindle_speed_rpm / 2000.0) * (feed_mm_rev / 0.10)
    cut *= (1.0 + POWER_WEAR_GAIN * vb_mm / vb_limit_mm) * (1.0 + POWER_HRC_GAIN * (hrc - hrc_mean))
    return POWER_IDLE_W + cut


def power_signal(
    mean_w: float, spindle_speed_rpm: float, rate_hz: float, noise: np.ndarray
) -> np.ndarray:
    """Spindle power trace, W: entry ramp (0.1 s), plateau, 1 % ripple at rotation frequency."""
    n = noise.size
    t = np.arange(n) / rate_hz
    ramp = np.clip(t / 0.1, 0.0, 1.0)
    rotation_hz = spindle_speed_rpm / 60.0
    trace = POWER_IDLE_W + (mean_w - POWER_IDLE_W) * ramp
    trace = trace * (1.0 + 0.01 * np.sin(2 * np.pi * rotation_hz * t)) + POWER_NOISE_W * noise
    return trace


def vibration_signal(
    vb_mm: float,
    vb_limit_mm: float,
    spindle_speed_rpm: float,
    rate_hz: float,
    chatter: float,
    chatter_hz: float,
    phase: float,
    chipped: bool,
    chip_event: bool,
    noise: np.ndarray,
) -> np.ndarray:
    """Acceleration trace, g.

    ``a(t) = σ(VB) · ε(t) + A_rot sin(2π f_rot t) + A_ch · s · sin(2π f_ch t + φ) + impulses``
    with ``σ(VB) = 0.05 (1 + 1.5 VB/VB_lim)`` g, ``f_rot = N/60``, chatter near
    ``f_ch`` (≈ 300 Hz) scaled by severity ``s``, one decaying impulse per
    revolution with a chipped edge and a stronger burst on the chipping cycle.
    """
    n = noise.size
    t = np.arange(n) / rate_hz
    rotation_hz = spindle_speed_rpm / 60.0
    sigma = VIB_BASE_G * (1.0 + VIB_WEAR_GAIN * vb_mm / vb_limit_mm)
    trace = sigma * noise + VIB_ROTATION_G * np.sin(2 * np.pi * rotation_hz * t)
    if chatter > 0:
        trace = trace + VIB_CHATTER_G * chatter * np.sin(2 * np.pi * chatter_hz * t + phase)
    if chipped or chip_event:
        period = rate_hz / rotation_hz
        amplitude = VIB_CHIP_IMPULSE_G * (3.0 if chip_event else 1.0)
        since = np.mod(np.arange(n) + phase * period / (2 * np.pi), period)
        trace = trace + amplitude * np.exp(-since / 3.0)
    return trace


def quantize(trace: np.ndarray, full_scale: float) -> np.ndarray:
    """Analogue value -> int16 ADC counts, saturating at ±full scale."""
    scale = full_scale / ADC_MAX
    return np.clip(np.rint(trace / scale), -ADC_MAX, ADC_MAX).astype(np.int16)


def dequantize(counts: np.ndarray, full_scale: float) -> np.ndarray:
    """int16 counts -> float32 value in the channel unit."""
    return (counts.astype(np.float64) * (full_scale / ADC_MAX)).astype(np.float32)
