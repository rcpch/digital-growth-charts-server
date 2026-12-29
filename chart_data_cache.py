"""Build and validate the named background curves during application startup."""

from contextlib import redirect_stdout
from itertools import product
from math import isfinite
from types import MappingProxyType

from rcpchgrowth import chart_functions, constants as c, global_functions
from rcpchgrowth import cdc, trisomy_21, trisomy_21_aap, turner, uk_who, who


CENTILE_FORMATS = (
    c.COLE_TWO_THIRDS_SDS_NINE_CENTILES,
    c.THREE_PERCENT_CENTILES,
    c.FIVE_PERCENT_CENTILES,
    c.EIGHTY_FIVE_PERCENT_CENTILES,
)

# Use the engine's sampling grids and age limits. Each component has its own
# grid, even where the same age occurs on both sides of a reference change.
REFERENCES = {
    c.UK_WHO: (uk_who, c.UK_WHO_REFERENCES),
    c.WHO: (who, c.WHO_REFERENCES),
    c.CDC: (cdc, c.CDC_REFERENCES),
    c.TRISOMY_21: (trisomy_21, (c.TRISOMY_21,)),
    c.TRISOMY_21_AAP: (trisomy_21_aap, c.TRISOMY_21_AAP_REFERENCES),
    c.TURNERS: (turner, (c.TURNERS,)),
}
AGE_GRIDS = {
    c.UK90_PRETERM: c.UK_90_PRETERM_AGES,
    c.UK_WHO_INFANT: c.WHO_2006_UNDER_TWOS_AGES,
    c.UK_WHO_CHILD: c.UK_WHO_2006_OVER_TWOS_AGES,
    c.UK90_CHILD: c.UK90_AGES,
    c.WHO_2006_INFANT: c.WHO_2006_UNDER_TWOS_AGES,
    c.WHO_2006_CHILD: c.WHO_2006_OVER_TWOS_AGES,
    c.WHO_2007_CHILD: c.WHO_2007_AGES,
    c.CDC_CHILD: c.CDC_TWO_TWENTY,
    c.TRISOMY_21: c.TRISOMY_21_AGES,
    c.TRISOMY_21_AAP_INFANT: c.TRISOMY_21_AAP_INFANT_AGES,
    c.TRISOMY_21_AAP_CHILD: c.TRISOMY_21_AAP_CHILD_AGES,
    c.TURNERS: c.TURNER_AGES,
}


def supported_charts():
    for key in product(CENTILE_FORMATS, c.REFERENCES, c.SEXES, c.MEASUREMENT_METHODS):
        _, reference, sex, method = key
        if reference != c.TURNERS or (sex == c.FEMALE and method == c.HEIGHT):
            yield key


def expected_ages(reference, component, sex, method):
    if component == c.CDC_INFANT:
        ages = {
            c.HEAD_CIRCUMFERENCE: c.CDC_TO_THREE_AGE,
            c.BMI: (),
        }.get(method, c.WHO_2006_UNDER_TWOS_AGES)
    elif reference == c.CDC and component != c.CDC_CHILD:
        # The engine retains an empty preterm component for CDC.
        ages = ()
    else:
        ages = AGE_GRIDS[component]
    engine, _ = REFERENCES[reference]
    return [age for age in ages if not engine.reference_data_absent(age, method, sex)[0]]


def expected_gap(key, component, centile, sds, age):
    _, reference, sex, method = key
    if component == c.UK90_PRETERM and method == c.BMI:
        # Only the WHO infant component supplies BMI at this join.
        return age == c.FORTY_TWO_WEEKS_GESTATION
    if centile != 99.99 or (component, sex, method) not in {
        (c.CDC_CHILD, c.FEMALE, c.WEIGHT),
        (c.TRISOMY_21, c.MALE, c.BMI),
    }:
        return False
    # An extreme line can be undefined for only part of its domain (#285).
    # Check the exact sample with the engine's inverse transform.
    return global_functions.measurement_from_sds(
        reference, round(sds, 4), method, sex, age
    ) is None


def validate_chart(key, chart):
    """Catch missing lines and points even if the engine swallowed an error."""
    centile_format, reference, sex, method = key
    _, components = REFERENCES[reference]
    centiles = chart_functions.select_centile_format(centile_format)
    sds_for_centile = global_functions.sds_for_centile
    if reference == c.UK_WHO and centile_format == c.COLE_TWO_THIRDS_SDS_NINE_CENTILES:
        sds_for_centile = global_functions.rounded_sds_for_centile
    if not isinstance(chart, list) or len(chart) != len(components):
        raise ValueError("Incomplete chart components")

    sds_values = [sds_for_centile(centile) for centile in centiles]
    for segment, component in zip(chart, components, strict=True):
        if (
            list(segment) != [component]
            or list(segment[component]) != [sex]
            or list(segment[component][sex]) != [method]
        ):
            raise ValueError(f"Expected component {component}")
        lines = segment[component][sex][method]
        if not centiles or [line["centile"] for line in lines] != centiles:
            raise ValueError(f"Unexpected centiles for {component}")
        ages = expected_ages(reference, component, sex, method)
        for line, sds in zip(lines, sds_values, strict=True):
            centile = line["centile"]
            points = line["data"]
            if not isfinite(line["sds"]) or line["sds"] != round(sds, 2):
                raise ValueError(f"Invalid SDS for {component} at {centile}")
            if len(points) != len(ages):
                raise ValueError(f"Invalid age grid for {component} at {centile}")
            for point, age in zip(points, ages, strict=True):
                if point["x"] != round(age, 4):
                    raise ValueError(f"Invalid age grid for {component} at {centile}")
                y = point["y"]
                if y is None:
                    valid = expected_gap(key, component, centile, sds, age)
                else:
                    valid = not isinstance(y, bool) and isfinite(y)
                if not valid or point["l"] != centile:
                    raise ValueError(f"Invalid point for {component} at {centile}, age {point['x']}")


def generate_chart_data_cache():
    """Return the complete matrix or fail startup with the offending key."""
    if set(REFERENCES) != set(c.REFERENCES):
        raise RuntimeError("The installed engine and API support different chart references")
    generated = {}
    for key in supported_charts():
        centile_format, reference, sex, method = key
        try:
            # The engine prints every out-of-domain age during generation.
            # Suppress that noise only during single-threaded startup.
            with redirect_stdout(None):
                chart = chart_functions.create_chart(
                    reference, centile_format, measurement_method=method, sex=sex
                )
                validate_chart(key, chart)
        except Exception as exc:
            raise RuntimeError(f"Failed to generate chart {key}: {exc}") from exc
        generated[key] = chart
    # Four formats, each with 5 full references (2 sexes x 4 methods)
    # and one Turner combination. A truncated engine registry must fail closed.
    if len(generated) != 164:
        raise RuntimeError(f"Expected 164 named charts, generated {len(generated)}")
    return MappingProxyType(generated)
