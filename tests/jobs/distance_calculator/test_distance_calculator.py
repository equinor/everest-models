import argparse
import math
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from ruamel.yaml import YAML

from everest_models.jobs.fm_distance_calculator import tasks as distance_tasks
from everest_models.jobs.fm_distance_calculator.config_model import (
    DistanceConfig,
    FaultCalculation,
    PolygonCalculation,
    PropertyFilter,
    WellCalculation,
)
from everest_models.jobs.fm_distance_calculator.tasks import (
    aggregate_distance,
    point_to_segment_distance_3d,
    run,
)
from everest_models.jobs.shared.validators import parse_file


def test_load_config_requires_distance_calculations(tmp_path):
    config_path = tmp_path / "config.yml"
    config_path.write_text("distance-calculations: []\n", encoding="utf-8")

    with pytest.raises(argparse.ArgumentTypeError, match="at least 1 item"):
        parse_file(str(config_path), DistanceConfig)


def test_load_config_validates_all_calculation_entries(tmp_path):
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        "distance_map: true\n"
        "distance-calculations:\n"
        "  - type: fault\n"
        "    name: F1\n"
        "    properties:\n"
        "      - name: sgas\n"
        "    aggregation: max\n"
        "    output: fault_distance\n"
        "  - type: well\n"
        "    name: PROD\n"
        "    properties:\n"
        "      - name: sgas\n"
        "      - name: swat\n"
        "        threshold: 0.2\n"
        "    distance_map: false\n"
        "    output: well_distance\n"
        "  - type: polygon\n"
        "    points: [[0, 0, 0], [1, 0, 0]]\n"
        "    properties:\n"
        "      - name: sgas\n"
        "        threshold: 0.1\n"
        "        date: 2040-01-01\n"
        "    aggregation: median\n"
        "    multiplier: 0.001\n"
        "    output: polygon_distance\n",
        encoding="utf-8",
    )

    config = parse_file(str(config_path), DistanceConfig)
    fault, well, polygon = config.distance_calculations

    assert config.distance_map is True

    assert isinstance(fault, FaultCalculation)
    assert fault.name == "F1"
    assert fault.aggregation == "max"
    assert fault.output == "fault_distance"
    assert [(p.name, p.threshold, p.date) for p in fault.properties] == [
        ("sgas", 0.0, None)
    ]
    assert fault.multiplier == 1.0
    assert fault.distance_map is None

    assert isinstance(well, WellCalculation)
    assert well.name == "PROD"
    assert well.output == "well_distance"
    assert well.aggregation == "min"
    assert well.distance_map is False
    assert [(p.name, p.threshold, p.date) for p in well.properties] == [
        ("sgas", 0.0, None),
        ("swat", 0.2, None),
    ]

    assert isinstance(polygon, PolygonCalculation)
    assert polygon.points == ((0, 0, 0), (1, 0, 0))
    assert polygon.aggregation == "median"
    assert polygon.multiplier == 0.001
    assert polygon.output == "polygon_distance"
    assert [(p.name, p.threshold, p.date) for p in polygon.properties] == [
        ("sgas", 0.1, date(2040, 1, 1))
    ]


@pytest.mark.parametrize("name", ["SGAS", "sgas", "PRESSURE", "FLOWATI+", "SOIL_1"])
def test_property_filter_accepts_dynamic_property_names(name):
    assert PropertyFilter(name=name).name == name


@pytest.mark.parametrize(
    "name",
    ["SGAS SWAT", "SGAS,SWAT", "SGAS, SWAT", "SG AS", ""],
)
def test_property_filter_rejects_invalid_property_names(name):
    with pytest.raises(ValidationError, match="string_pattern_mismatch"):
        PropertyFilter(name=name)


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        pytest.param({}, "missing", id="missing"),
        pytest.param({"properties": []}, "too_short", id="empty"),
    ],
)
def test_config_requires_at_least_one_property(fields, error):
    calculation = {"type": "well", "name": "PROD", "output": "distance", **fields}

    with pytest.raises(ValidationError) as exc_info:
        DistanceConfig.model_validate({"distance-calculations": [calculation]})

    assert exc_info.value.errors()[0]["type"] == error


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        pytest.param({"multiplier": 0}, "value_error", id="zero-multiplier"),
        pytest.param(
            {"multiplier": math.inf}, "finite_number", id="infinite-multiplier"
        ),
    ],
)
def test_config_rejects_invalid_calculation_fields(fields, error):
    calculation = {
        "type": "well",
        "name": "PROD",
        "properties": [{"name": "SGAS"}],
        "output": "distance",
        **fields,
    }

    with pytest.raises(ValidationError) as exc_info:
        DistanceConfig.model_validate({"distance-calculations": [calculation]})

    assert exc_info.value.errors()[0]["type"] == error


def test_reference_schema_matches_model(reference_docs):
    schema_path = reference_docs / "distance_calculator" / "config.yml"
    schema = YAML(typ="safe").load(schema_path)

    assert schema == DistanceConfig.commented_map(minimal=False)


def test_example_config_is_valid():
    config_path = (
        Path(__file__).parents[3]
        / "docs"
        / "reference"
        / "distance_calculator"
        / "example.yml"
    )
    parse_file(str(config_path), DistanceConfig)


@pytest.mark.parametrize(
    ("aggregation", "expected"),
    [
        ("min", (2, 1.0)),
        ("max", (0, 5.0)),
        ("mean", (None, 3.0)),
        ("median", (None, 3.0)),
    ],
)
def test_aggregate_distance(aggregation, expected):
    assert (
        aggregate_distance([(0, 5.0), (1, math.inf), (2, 1.0), (3, 3.0)], aggregation)
        == expected
    )


def test_aggregate_distance_excludes_exact_zero():
    assert aggregate_distance([(0, 0.0), (1, 2.0)], "min") == (1, 2.0)
    assert aggregate_distance([(0, 0.0)], "min") == (None, None)


@pytest.mark.parametrize(
    ("point", "start", "end", "expected"),
    [
        pytest.param((1, 2, 0), (0, 0, 0), (3, 0, 0), 2.0, id="perpendicular"),
        pytest.param((1, 0, 0), (0, 0, 0), (3, 0, 0), 0.0, id="on-segment"),
        pytest.param((0, 0, 0), (0, 0, 0), (3, 0, 0), 0.0, id="at-start"),
        pytest.param((3, 0, 0), (0, 0, 0), (3, 0, 0), 0.0, id="at-end"),
        pytest.param((-3, 4, 0), (0, 0, 0), (3, 0, 0), 5.0, id="beyond-start"),
        pytest.param((6, 4, 0), (0, 0, 0), (3, 0, 0), 5.0, id="beyond-end"),
        pytest.param((1, 1, 1), (1, 1, 1), (1, 1, 1), 0.0, id="zero-length-on-point"),
        pytest.param((4, 6, 3), (1, 2, 3), (1, 2, 3), 5.0, id="zero-length"),
        pytest.param((0, 0, 3), (0, 0, 0), (3, 0, 0), 3.0, id="depth-offset"),
        pytest.param((1, 1, 1), (0, 0, 0), (2, 2, 2), 0.0, id="diagonal-on-segment"),
        pytest.param((1, 0, 0), (0, 0, 0), (0, 0, 2), 1.0, id="vertical-segment"),
        pytest.param((0, 0, 1), (0, 0, -2), (0, 0, 2), 0.0, id="negative-depth"),
        pytest.param(
            (3, 0, -4), (0, 0, -2), (0, 0, -2), math.sqrt(13), id="zero-length-negative"
        ),
        pytest.param((1, 0, 0), (3, 0, 0), (0, 0, 0), 0.0, id="reversed-segment"),
    ],
)
def test_point_to_segment_distance(point, start, end, expected):
    distance = point_to_segment_distance_3d(point, start, end)
    assert distance >= 0.0
    assert distance == pytest.approx(expected)


@pytest.fixture
def resinsight_case(monkeypatch):
    monkeypatch.setattr(
        distance_tasks,
        "rips",
        SimpleNamespace(
            PropertyType=SimpleNamespace(
                GENERATED="generated", DYNAMIC_NATIVE="dynamic"
            )
        ),
    )

    def build(centers, values_by_timestep=None, **case_attributes):
        values_by_timestep = values_by_timestep or [[0.4] * len(centers)]
        points = [SimpleNamespace(x=x, y=y, z=z) for x, y, z in centers]
        grid = SimpleNamespace(
            dimensions=lambda: SimpleNamespace(i=len(centers), j=1, k=1),
            cell_centers=Mock(return_value=points),
        )
        case = SimpleNamespace(
            grid=lambda _index: grid,
            cell_info_for_active_cells=lambda: [
                SimpleNamespace(
                    grid_index=0, local_ijk=SimpleNamespace(i=index, j=0, k=0)
                )
                for index in range(len(centers))
            ],
            time_steps=lambda: [
                date(2040 + step, 1, 1) for step in range(len(values_by_timestep))
            ],
            grid_property=lambda _kind, _keyword, step, _grid: values_by_timestep[step],
        )
        for name, value in case_attributes.items():
            setattr(case, name, value)
        return case

    return build


def test_fault_distance_uses_generated_resinsight_property_and_excludes_zero(
    resinsight_case, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    fault = SimpleNamespace(fault_name="F4")
    view = SimpleNamespace(
        fault_collection=lambda: SimpleNamespace(faults=lambda: [fault]),
        add_fault_distance=lambda _name, _faults: SimpleNamespace(
            result_name="F4_DISTANCE"
        ),
    )
    properties = {"generated": [0.0, 7.5], "dynamic": [0.4, 0.4]}
    case = resinsight_case(
        [(14.0, 23.0, 1500.0), (26.0, 28.0, 1500.0)],
        views=lambda: [view],
        grid_property=lambda kind, _keyword, _step, _grid: properties[kind],
    )

    run(
        DistanceConfig.model_validate(
            {
                "distance-calculations": [
                    {
                        "type": "fault",
                        "name": "F4",
                        "properties": [{"name": "SGAS"}],
                        "output": "F4_DISTANCE",
                    }
                ]
            }
        ),
        case,
    )
    assert (tmp_path / "F4_DISTANCE").read_text() == "7.5\n"


def test_no_cells_passing_property_filter_fails_before_fault_distance_calculation(
    resinsight_case,
):
    case = resinsight_case([(14.0, 23.0, 1500.0)], [[0.05]], views=Mock())
    config = DistanceConfig.model_validate(
        {
            "distance-calculations": [
                {
                    "type": "fault",
                    "name": "F4",
                    "properties": [{"name": "SGAS", "threshold": 0.3}],
                    "output": "F4_DISTANCE",
                }
            ]
        }
    )

    with pytest.raises(RuntimeError, match="F4_DISTANCE: no finite positive distance"):
        run(config, case)
    case.views.assert_not_called()


def test_well_distance_uses_connected_cells_and_excludes_zero(
    resinsight_case, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    connection = SimpleNamespace(grid_index=0, ijk=SimpleNamespace(i=1, j=0, k=0))
    well = SimpleNamespace(name="LEG_1", cells=lambda _time_step: [connection])
    case = resinsight_case(
        [(10.0, 20.0, 1500.0), (13.0, 24.0, 1500.0)], simulation_wells=lambda: [well]
    )

    run(
        DistanceConfig.model_validate(
            {
                "distance-calculations": [
                    {
                        "type": "well",
                        "name": "LEG_1",
                        "properties": [{"name": "SGAS"}],
                        "output": "LEG_1_DISTANCE",
                    }
                ]
            }
        ),
        case,
    )
    assert (tmp_path / "LEG_1_DISTANCE").read_text() == "5\n"


POLYGON_POINTS = [[10, 20, 1500], [40, 20, 1500]]
POLYGON_CELL_CENTERS = [(15.0, 23.0, 1500.0), (25.0, 28.0, 1500.0)]


@pytest.mark.parametrize(
    ("default_distance_map", "calculation_options", "expected_map", "expected_scalar"),
    [
        pytest.param({}, {}, False, "3\n", id="default-no-map"),
        pytest.param(
            {"distance_map": True},
            {"multiplier": 2},
            True,
            "6\n",
            id="inherit-and-multiply",
        ),
        pytest.param(
            {"distance_map": True},
            {"distance_map": False},
            False,
            "3\n",
            id="disable-map",
        ),
        pytest.param({}, {"distance_map": True}, True, "3\n", id="enable-map"),
    ],
)
def test_run_defaults_aggregation_and_distance_map(
    resinsight_case,
    tmp_path,
    monkeypatch,
    default_distance_map,
    calculation_options,
    expected_map,
    expected_scalar,
):
    monkeypatch.chdir(tmp_path)
    case = resinsight_case(POLYGON_CELL_CENTERS)
    calculation = {
        "type": "polygon",
        "points": POLYGON_POINTS,
        "properties": [{"name": "SGAS"}],
        "output": "P1_POLYGON_DISTANCE",
        **calculation_options,
    }
    config = DistanceConfig.model_validate(
        {"distance-calculations": [calculation], **default_distance_map}
    )

    run(config, case)
    assert (tmp_path / "P1_POLYGON_DISTANCE").read_text() == expected_scalar
    map_path = tmp_path / "P1_POLYGON_DISTANCE_map"
    assert map_path.exists() is expected_map
    if expected_map:
        map_text = map_path.read_text()
        assert map_text.startswith("P1_POLYGON_DISTANCE\n")
        assert map_text.endswith("/\n")
        map_values = [float(value) for value in map_text.split()[1:-1]]
        multiplier = calculation_options.get("multiplier", 1.0)
        assert map_values == [3.0 * multiplier, 8.0 * multiplier]


@pytest.mark.parametrize(
    ("output_date", "expected_distance", "expected_cell_count", "expected_scope"),
    [
        (None, "3\n", 2, "all timesteps"),
        ("2040-01-01", "8\n", 1, "2040-01-01"),
    ],
)
def test_output_date_controls_timestep_filter(
    resinsight_case,
    tmp_path,
    monkeypatch,
    caplog,
    output_date,
    expected_distance,
    expected_cell_count,
    expected_scope,
):
    monkeypatch.chdir(tmp_path)
    case = resinsight_case(POLYGON_CELL_CENTERS, [[0.05, 0.35], [0.35, 0.05]])
    config = DistanceConfig.model_validate(
        {
            "distance-calculations": [
                {
                    "type": "polygon",
                    "points": POLYGON_POINTS,
                    "properties": [
                        {"name": "sgas", "threshold": 0.25, "date": output_date}
                    ],
                    "output": "P1_POLYGON_DISTANCE",
                }
            ]
        }
    )

    run(config, case)
    assert (tmp_path / "P1_POLYGON_DISTANCE").read_text() == expected_distance
    assert (
        f"SGAS >= 0.25 @ {expected_scope} ({expected_cell_count} cells)" in caplog.text
    )


def test_properties_select_cells_passing_all_filters_on_their_own_dates(
    resinsight_case, tmp_path, monkeypatch, caplog
):
    monkeypatch.chdir(tmp_path)
    case = resinsight_case(
        [*POLYGON_CELL_CENTERS, (55.0, 21.0, 1500.0)],
        [[0.35, 0.4, 0.05], [0.05, 0.45, 0.5]],
    )
    config = DistanceConfig.model_validate(
        {
            "distance-calculations": [
                {
                    "type": "polygon",
                    "points": POLYGON_POINTS,
                    "properties": [
                        {"name": "sgas", "threshold": 0.25, "date": "2040-01-01"},
                        {"name": "swat", "threshold": 0.25, "date": "2041-01-01"},
                    ],
                    "aggregation": "max",
                    "output": "P1_POLYGON_DISTANCE",
                }
            ]
        }
    )

    run(config, case)
    assert (tmp_path / "P1_POLYGON_DISTANCE").read_text() == "8\n"
    assert (
        "SGAS >= 0.25 @ 2040-01-01 AND SWAT >= 0.25 @ 2041-01-01 (1 cells)"
        in caplog.text
    )


@pytest.mark.parametrize(
    ("target", "measure_owner", "measure_name", "expected_early", "expected_late"),
    [
        ({"type": "well", "name": "PROD"}, math, "dist", "23\n", "12\n"),
        (
            {"type": "polygon", "points": [[10, 0, 0], [10, 5, 0]]},
            distance_tasks,
            "point_to_segment_distance_3d",
            "27\n",
            "16\n",
        ),
    ],
    ids=["well", "polygon"],
)
def test_scalar_distances_only_measure_selected_cells(
    resinsight_case,
    target,
    measure_owner,
    measure_name,
    expected_early,
    expected_late,
    tmp_path,
    monkeypatch,
):
    monkeypatch.chdir(tmp_path)
    measure = Mock(wraps=getattr(measure_owner, measure_name))
    monkeypatch.setattr(measure_owner, measure_name, measure)
    centers = [(14.0, 0.0, 0.0), (26.0, 0.0, 0.0), (37.0, 0.0, 0.0), (49.0, 0.0, 0.0)]
    well = SimpleNamespace(
        name="PROD",
        cells=lambda _: [
            SimpleNamespace(grid_index=0, ijk=SimpleNamespace(i=0, j=0, k=0))
        ],
    )
    saturations = [[0.05, 0.05, 0.4, 0.05], [0.05, 0.4, 0.4, 0.05]]

    def grid_property(_kind, _keyword, step, _grid):
        if step == 0:
            case.grid(0).cell_centers.assert_not_called()
        return saturations[step]

    case = resinsight_case(
        centers,
        saturations,
        simulation_wells=lambda: [well],
        grid_property=grid_property,
    )
    config = DistanceConfig.model_validate(
        {
            "distance-calculations": [
                {
                    **target,
                    "properties": [{"name": "SGAS", "threshold": 0.3, "date": report}],
                    "output": output,
                }
                for report, output in [
                    ("2040-01-01", "early"),
                    ("2041-01-01", "late"),
                    ("2040-01-01", "early_again"),
                ]
            ]
        }
    )

    run(config, case)
    assert (tmp_path / "early").read_text() == expected_early
    assert (tmp_path / "late").read_text() == expected_late
    assert (tmp_path / "early_again").read_text() == expected_early
    case.grid(0).cell_centers.assert_called_once_with()
    assert [call.args[0] for call in measure.call_args_list] == [
        (37, 0, 0),
        (26, 0, 0),
    ]


@pytest.mark.parametrize(
    "dimensions", [(1, 1, 1), (3, 4, 5), (2, 7, 3), (1, 4, 3), (4, 1, 3), (4, 3, 1)]
)
def test_flat_index_and_one_based_ijk_roundtrip(dimensions):
    for index in range(math.prod(dimensions)):
        i, j, k = distance_tasks._one_based_ijk(index, dimensions)
        ijk = SimpleNamespace(i=i - 1, j=j - 1, k=k - 1)
        assert distance_tasks._flat_index(ijk, dimensions) == index
