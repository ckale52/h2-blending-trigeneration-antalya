# Hydrogen blending in a natural gas trigeneration system with photovoltaic generation

Analysis, data and results of the study

**Techno-economic and operational CO2 assessment of hydrogen blending in a natural gas
trigeneration system with photovoltaic generation: a case study in Antalya, Türkiye**

The study models a 160 kWe gas-engine trigeneration plant (CHP engine, hot-water absorption
chiller, electric chiller, electric boiler) serving a large hotel in Antalya, over the 8760 hours
of one year. Hydrogen produced on site by a PEM electrolyser is blended into the engine fuel at
5, 10, 15 and 20 vol%. The photovoltaic array, converter, electrolyser and hydrogen tank are
selected in HOMER Pro, and each blending scenario is compared with two references: the plant
supplied by the grid alone and the plant with the same photovoltaic array and no hydrogen.

## The analysis

The whole analysis is in one file, `analysis.py`, written in the order in which it is carried
out. Each stage is one function; running the file runs the stages in order.

```
python analysis.py           stages that need only Python
python analysis.py --all     also the building simulation (EnergyPlus) and the HOMER Pro model files
```

| Stage | Function | What it does | Main result |
|---|---|---|---|
| 1.1 | `building_simulation` | Hourly electricity, heating and cooling demand of the hotel from the building energy simulation | `study/01_demand/data/antalya_large_hotel_8760h_STD2022.csv` |
| 1.2 | `weather_resources` | Solar irradiance and temperature series for HOMER Pro | `study/01_demand/data/homer_solar_ghi_tmyx.csv`, `homer_temperature_tmyx.csv` |
| 1.3-1.6 | `site_climate_figure`, `demand_figures`, `methodology_flowchart`, `system_diagram` | Figures of the site, the demand, the method and the system | `study/01_demand/output/` |
| 2.1 | `plant_simulation` | Hourly operation of the trigeneration plant: engine dispatch, heat recovery, absorption cooling, load left to the grid | `study/02_plant/data/step1_simulation_results.csv` |
| 2.3-2.4 | `supplied_figure`, `unmet_figure` | Energy supplied by the plant and load left to the grid | `study/02_plant/output/` |
| 3.1 | `fuel_split` | Natural gas and hydrogen quantities for each blending ratio | `study/03_fuel/data/step2_parametric_results.csv`, `step2_summary_report.csv` |
| 3.2 | `fuel_figures` | Fuel consumption figures | `study/03_fuel/output/` |
| 4.1 | `homer_loads` | Electrical load and hydrogen load series for HOMER Pro | `study/04_homer_inputs/data/` |
| 5.2 | `homer_model_files` | Costs, tariffs, equipment data, search spaces and sensitivity values; model files of the five cases | `study/05_homer_models/main/tank0/*.homer` |
| 6.1 | `evaluation` | Operational expenditure, total net present cost, net CO2, effect of hydrogen, levelised cost of hydrogen, sensitivity | `study/06_evaluation/output/main/` |

The model files of stage 5 are simulated in HOMER Pro, and the result tables exported from it are
read by stage 6 from `study/06_evaluation/data/main/tank0/`.

## Folders

```
analysis.py
study/
  01_demand/         data/ building model, weather file, hourly demand        output/ figures
  02_plant/          data/ hourly plant simulation                            output/ figures
  03_fuel/           data/ fuel quantities by blending ratio                  output/ figures
  04_homer_inputs/   data/ load series for HOMER Pro                          output/ figures
  05_homer_models/   template model files;  main/tank0/ model files of the five cases with their results
  06_evaluation/     data/main/tank0/ results exported from HOMER Pro         output/main/ result tables and figures
```

## Result tables

`study/06_evaluation/output/main/`

| File | Content |
|---|---|
| `step4_main_table.csv` | Capital cost, operational expenditure, total net present cost and net CO2 of the references and the selected systems |
| `step4_hydrogen_effect.csv` | Effect of hydrogen relative to the grid-PV system at each ratio: cost, emissions, origin of the electrolyser electricity, levelised cost of hydrogen, electrolyser operation |
| `step4_best_by_pv.csv` | System of lowest net present cost for each array capacity and blending ratio, with and without a tank |
| `step4_all_systems_base.csv` | Every feasible system of the base case |
| `step4_npc_breakdown.csv` | Cash-flow components of the total net present cost |
| `step4_sensitivity.csv` | One-at-a-time sensitivity cases |
| `step4_engine_efficiency_bound.csv` | Effect of a higher engine efficiency under blending |
| `step4_map_sellback_ef.csv` | Cost of the CO2 avoided against export price and grid emission factor |

## Requirements

- Python 3 with `numpy`, `pandas` and `matplotlib`.
- EnergyPlus 26.1 for stage 1.1. The hourly demand it produces is included, so the later stages run without it.
- HOMER Pro 3.16 for stage 5. The model files with their results and the exported result tables
  are included, so stage 6 runs without it.

## Inputs and their sources

- Building model: U.S. Department of Energy Commercial Prototype Building Models, Large Hotel,
  ASHRAE 90.1-2022 (`study/01_demand/data/ASHRAE901_HotelLarge_STD2022_Tampa.idf`).
- Weather: TMYx typical meteorological year for Antalya Airport, 2009-2023, Climate.OneBuilding.Org
  (`study/01_demand/data/TUR_AL_Antalya.AP.173000_TMYx.2009-2023.epw`).
- Equipment data, costs, tariffs and emission factors are given with their sources in the article.

## Licence

- `analysis.py` is released under the MIT License (`LICENSE`).
- The data and result files produced in this study (the hourly demand and plant series, the load
  series, the HOMER Pro model files and their exported results, the result tables and the figures)
  are released under the Creative Commons Attribution 4.0 International licence (CC BY 4.0).
- The building model and the weather file are the work of their sources, named under "Inputs and
  their sources", and remain under the terms of those sources.
