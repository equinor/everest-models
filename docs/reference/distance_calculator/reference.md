# Distance Calculator

This EVEREST distance calculator forward model was developed to allow
distance calculation between dynamic reservoir properties (such as gas
saturation) and objectives, for instance, faults and legacy wells. To allow
flexibility, polygonal objectives can be defined using coordinates if they
are not defined in ResInsight.

## How it works

![Distance calculation steps: select cells by a dynamic property, measure the
distance from each selected cell to the target, and keep the minimum and
maximum](steps.png)

For each calculation, cells are selected by a dynamic property (here a gas
plume), the distance from every selected cell to the target (a fault or a well)
is computed, and the aggregation (here `min` and `max`) summarizes these
distances into a single value.

## Example

```yaml
{!> reference/distance_calculator/example.yml!}
```

## Configuration

Each entry in `distance-calculations` describes one calculation.

### `type`

One of `fault`, `well` or `polygon`, selecting what to measure the distance to.

### `name` / `points`

Use `name` for a `fault` or simulation `well`, as named in ResInsight. For a
`polygon`, use `points` instead: an open 3D polyline of
`[easting, northing, positive-down depth]` points, with at least two points.
Positive-down depths are adjusted to the grid's Z convention.

### `properties`

Selects the cells to measure from. Each entry has a property `name`, an
inclusive `threshold` and an optional report `date`. When several entries are
given, a cell is selected only if it meets every entry; the entries may use
different dates.

### `aggregation`

How the distances from the selected cells are summarized: `min`, `max`, `mean`
or `median`. Distances use the grid's coordinate units, typically meters.

### `output` and `multiplier`

`output` is the file receiving the resulting scalar distance. `multiplier`
scales the scalar and the map values, for example `0.001` to convert meters to
kilometers.

### `distance_map`

Writes a distance map as `<output>_map`. It can be set per calculation, or at
the top level as the default for all calculations. The map contains values for
all cells in grid 0, not just the cells that passed the property filter, and can
be loaded in ResInsight with **Add Input Properties**. Non-finite map values are
written as zero.

### Configuration schema

This template is generated from the Pydantic config models and can also be
printed with `fm_distance_calculator --schema`.

```yaml
{!> reference/distance_calculator/config.yml!}
```
