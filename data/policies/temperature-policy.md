# Cold chain temperature policy

This is a synthetic policy written for the PolarOps demonstration.

## Chilled produce (CT-CHILLED)

Chilled produce must be kept between 2 and 8 degrees Celsius during transit.
A reading outside this range is a temperature excursion.

## Frozen goods (CT-FROZEN)

Frozen goods must be kept at minus 18 degrees Celsius or colder during transit.
A reading warmer than minus 18 degrees Celsius is a temperature excursion.

## Sensor readings

Each shipment carries at least one temperature probe. A reading outside the range from
any probe counts, even when another probe disagrees.

## Excursion duration

A chilled excursion that lasts longer than 30 minutes must be recorded as an incident.
A frozen excursion that lasts longer than 15 minutes must be recorded as an incident.
A single reading does not prove that refrigeration equipment has failed.
