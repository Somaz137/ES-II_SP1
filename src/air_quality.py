"""Air quality index from the dust estimate (EPA table), and the Bosch index state for the System page."""
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
import math

# bsec_datatypes.h (BSEC2 1.10.2610) describes IAQ accuracy 0 as "Stabilization / run-in
# ongoing", 1 as "Low accuracy", 2 as "Medium accuracy: auto-trimming ongoing" and 3 as
# "High accuracy". The project shows the index from accuracy 2. A project decision.
IAQ_MIN_ACCURACY = 2

# BME680 gas-sensor fault: on this module the gas element reads open-circuit whenever the
# heater is at temperature, so gas_ohms is 12917166 (float maths can give 12917167). Bench
# tests 2026-11-27/28. This many fresh readings in a row within the tolerance is a fault.
# It clears only after GAS_FAULT_CLEAR_READINGS fresh readings in a row outside the window: after
# a BME680 restart the first reading can be real while the heater is not yet hot.
GAS_FAULT_OHMS = 12917166
GAS_FAULT_TOLERANCE = 2
GAS_FAULT_READINGS = 3
GAS_FAULT_CLEAR_READINGS = 20
GAS_FAULT_MESSAGE = "Not available: gas sensor fault"


def gas_stuck(gas_ohms):
    """True when the gas resistance is within the tolerance of the open-circuit fault value."""
    if isinstance(gas_ohms, bool) or not isinstance(gas_ohms, (int, float)):
        return False
    return abs(gas_ohms - GAS_FAULT_OHMS) <= GAS_FAULT_TOLERANCE


def air_quality_state(iaq, accuracy, reading_current, gas_fault=False):
    """current, calibrating or unavailable. Only a current index may be shown as a value."""
    if gas_fault or not reading_current or accuracy is None:
        return "unavailable"
    if accuracy < IAQ_MIN_ACCURACY:
        return "calibrating"
    return "current" if iaq is not None else "unavailable"


def dust_index(ug_m3, breakpoints):
    """Air quality index (an integer) for a dust estimate in µg/m³, by the EPA equation.

    The estimate is cut (not rounded) to 1 decimal, then Ip = (IHi - ILo) / (BPHi - BPLo)
    * (Cp - BPLo) + ILo, rounded to the nearest integer. Above the top row the top slope
    goes on, as the EPA says for values over 500. None when there is no estimate.
    """
    if (isinstance(ug_m3, bool) or not isinstance(ug_m3, (int, float)) or not math.isfinite(ug_m3)
            or not breakpoints):
        return None
    # Decimal keeps 9.1 as 9.1: a binary float can fall just below it and change the row.
    cut = max(Decimal(0), Decimal(repr(float(ug_m3))).quantize(Decimal("0.1"), rounding=ROUND_DOWN))
    row = next((row for row in breakpoints if cut <= Decimal(repr(float(row["c_high"])))), breakpoints[-1])
    c_low, c_high = Decimal(repr(float(row["c_low"]))), Decimal(repr(float(row["c_high"])))
    i_low, i_high = Decimal(row["i_low"]), Decimal(row["i_high"])
    index = (i_high - i_low) / (c_high - c_low) * (cut - c_low) + i_low
    return int(index.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def index_word(index, breakpoints):
    """The EPA category word of an index; the top word for any index above the table."""
    if index is None:
        return None
    for row in breakpoints:
        if index <= row["i_high"]:
            return row["word"]
    return breakpoints[-1]["word"]


def index_buckets(dust_buckets, breakpoints):
    """The index for each trend bucket of the dust series, computed when the page asks.

    The index rises with the concentration, so the lowest and highest dust value of a bucket
    give the lowest and highest index. Nothing extra is stored.
    """
    return [{"at": bucket["at"], "avg": dust_index(bucket["avg"], breakpoints),
             "min": dust_index(bucket["min"], breakpoints), "max": dust_index(bucket["max"], breakpoints)}
            for bucket in dust_buckets]
