# unit_converter.py
# Converts submitted vital sign values into the standard unit used for rule checks.
# This runs BEFORE ValidationService so every rule compares values in the same unit.
#
# Standard units used in this project:
#   temperature_f :Fahrenheit (matches the temperature_f rows in reference_ranges)
#   weight_kg :kilograms (planned: weight rows are not in reference_ranges yet)


class UnitConverter:

    def convert(self, field, value, unit):
        """
        Takes the field name, the submitted value, and the unit it was submitted in.
        Returns a dictionary with the original value/unit AND the converted value/unit.
        If no conversion is needed, the normalized value equals the submitted value.
        """

        # Temperature: convert Celsius to Fahrenheit.
        # The reference_ranges table stores temperature thresholds in Fahrenheit
        # (the field name is "temperature_f"), so Celsius submissions must be converted.
        # unit.upper() makes the check work for "C" and "c".
        if field == "temperature_f" and unit.upper() == "C":
            converted = self._celsius_to_fahrenheit(value)
            return {
                "submitted_value": value,
                "submitted_unit": "C",
                "normalized_value": converted,
                "normalized_unit": "F"
            }

        # Weight: convert pounds to kilograms.
        # Kilograms is the standard unit chosen for weight in this project.
        # Accepts several spellings of pounds: "LB", "LBS", "POUNDS" (any capitalization).
        if field == "weight_kg" and unit.upper() in ["LB", "LBS", "POUNDS"]:
            converted = self._pounds_to_kg(value)
            return {
                "submitted_value": value,
                "submitted_unit": "lbs",
                "normalized_value": converted,
                "normalized_unit": "kg"
            }

        # No conversion needed: the submitted unit is already the standard unit.
        # Return the value unchanged so the rest of the pipeline gets the same
        # dictionary shape every time.
        return {
            "submitted_value": value,
            "submitted_unit": unit,
            "normalized_value": value,
            "normalized_unit": unit
        }

    def _celsius_to_fahrenheit(self, celsius):
        """
        Converts a Celsius temperature to Fahrenheit.
        Formula: multiply by 9/5, then add 32.
        Example: 37.0 C becomes 98.6 F.
        round(..., 2) keeps two decimal places.
        """
        return round((celsius * 9 / 5) + 32, 2)

    def _pounds_to_kg(self, pounds):
        """
        Converts pounds to kilograms.
        Formula: multiply by 0.453592.
        Example: 150 lbs becomes 68.04 kg.
        """
        return round(pounds * 0.453592, 2)

