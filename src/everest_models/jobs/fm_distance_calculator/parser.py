import argparse
from functools import partial
from pathlib import Path

from everest_models.jobs.shared.arguments import (
    SchemaAction,
    bootstrap_parser,
    get_parser,
)
from everest_models.jobs.shared.validators import parse_file

from .config_model import DistanceConfig

SCHEMAS = {"-c/--config": DistanceConfig}


@bootstrap_parser
def build_argument_parser(skip_type: bool = False) -> argparse.ArgumentParser:
    SchemaAction.register_models(SCHEMAS)
    parser, required_group = get_parser(
        description="Calculate distances to faults, wells, or configured polylines."
    )
    required_group.add_argument(
        "-c",
        "--config",
        required=True,
        type=partial(parse_file, schema=DistanceConfig) if not skip_type else str,
        help="Distance calculation configuration file in YAML format.",
    )
    model_group = parser.add_argument_group("case input")
    model_group.add_argument(
        "-cn",
        "--case-name",
        dest="case_name",
        type=Path if not skip_type else str,
        help="Case base path, for example model/CASE (reads model/CASE.EGRID).",
    )
    parser.add_argument(
        "--resinsight",
        default="",
        help="Path to ResInsight executable; otherwise use rips configuration or $RESINSIGHT_EXECUTABLE.",
    )
    return parser
