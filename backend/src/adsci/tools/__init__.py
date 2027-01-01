"""Tools the agent can call."""


def registry_tools() -> list:
    from adsci.tools.advanced_tools import (
        BootstrapTool,
        ChangePointTool,
        ConcentrationTool,
        FunnelTool,
        PlanExperimentTool,
        RFMTool,
        SurvivalTool,
    )
    from adsci.tools.causal_tools import DiDTool, ITSTool, PropensityTool
    from adsci.tools.chart_tool import CreateChartTool
    from adsci.tools.context_tool import SearchContextTool
    from adsci.tools.experiment_tools import ABTestTool, CohortTool, WhatIfTool
    from adsci.tools.insight_tools import ExplainChangeTool, RegressionTool
    from adsci.tools.model_tool import TrainModelTool
    from adsci.tools.profile_tool import ProfileTool
    from adsci.tools.python_tool import RunPythonTool
    from adsci.tools.sql_tool import RunSQLTool
    from adsci.tools.stats_tool import StatsTestTool
    from adsci.tools.timeseries_tools import AnomalyTool, ForecastTool, SegmentTool

    return [ProfileTool(), RunSQLTool(), RunPythonTool(), CreateChartTool(), StatsTestTool(), TrainModelTool(), ForecastTool(), AnomalyTool(), SegmentTool(),
            ABTestTool(), CohortTool(), WhatIfTool(), ExplainChangeTool(), RegressionTool(),
            SurvivalTool(), FunnelTool(), RFMTool(), ConcentrationTool(), ChangePointTool(), BootstrapTool(),
            PlanExperimentTool(), DiDTool(), PropensityTool(), ITSTool(), SearchContextTool()]
