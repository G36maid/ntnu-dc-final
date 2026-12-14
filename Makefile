# Group 10 TCP RTT fairness experiments, using a configured ns-3.48 tree.
NS3_DIR ?= ns-3
NS3 ?= uv run --no-project python ./ns3
PY ?= uv run python
TECTONIC ?= tectonic
JOBS ?= 4
PAR ?= 4

# Standalone analysis can infer a custom seed set and duration from the data.
checkpoint_args := $(if $(SEEDS),--seeds $(SEEDS)) $(if $(SIM_TIME),--sim-time $(SIM_TIME))
final_args := $(if $(FINAL_SEEDS),--seeds $(FINAL_SEEDS)) $(if $(SIM_TIME),--sim-time $(SIM_TIME))
SEEDS ?= 1 2 3
FINAL_SEEDS ?= 1 2 3 4 5
SIM_TIME ?= 60

.DEFAULT_GOAL := build
.PHONY: build smoke test sweep analysis all final-sweep final-analysis final demo-sweep demo documents clean

build:
	@test -f "$(NS3_DIR)/ns3" || { echo 'Initialize the ns-3 submodule or set NS3_DIR.' >&2; exit 1; }
	@cmp -s src/fairness.cc "$(NS3_DIR)/scratch/fairness.cc" || cp src/fairness.cc "$(NS3_DIR)/scratch/"
	cd "$(NS3_DIR)" && $(NS3) build -j "$(JOBS)" scratch/fairness

# Ask the wrapper for the active profile's binary AFTER building. This handles
# custom output directories, release builds with no suffix and old profiles.
fairness = $$(cd "$(NS3_DIR)" && $(NS3) run --no-build --command-template='echo %s' scratch/fairness)

smoke sweep analysis: root := $(or $(RESULTS),results)
sweep analysis: matrix := checkpoint
sweep analysis: seeds := $(SEEDS)
final-sweep final-analysis documents: root := $(or $(RESULTS),results/final)
final-sweep final-analysis: matrix := final
final-sweep final-analysis: seeds := $(FINAL_SEEDS)
demo-sweep demo: root := $(or $(RESULTS),results/demo)
demo-sweep demo: matrix := demo
demo-sweep demo: seeds := 1

smoke: build
	mkdir -p "$(root)/smoke"
	@prog="$(fairness)" && "$$prog" --flows=3 --algos=reno,cubic,bbr --qdisc=fifo \
		--traffic=bulk --simTime=20 --seed=1 --outDir="$(root)/smoke" --tag=smoke

test: build
	@prog="$(fairness)" && FAIRNESS_BINARY="$$prog" $(PY) -m unittest discover -s tests -v

sweep final-sweep demo-sweep: build
	@prog="$(fairness)" && bash scripts/run-sweep.sh "$$prog" "$(root)/sweep" $(seeds) \
		--matrix $(matrix) --par "$(PAR)" --sim-time "$(SIM_TIME)"

# Ensure analysis follows the sweep even under make -j. A standalone analysis
# target must never start a simulator or rebuild ns-3.
all: sweep analysis
final: final-sweep final-analysis
documents: final-analysis
demo: demo-sweep
ifneq ($(filter all sweep,$(MAKECMDGOALS)),)
analysis: sweep
checkpoint_args := --seeds $(SEEDS) --sim-time $(SIM_TIME)
endif
ifneq ($(filter final final-sweep,$(MAKECMDGOALS)),)
final-analysis: final-sweep
final_args := --seeds $(FINAL_SEEDS) --sim-time $(SIM_TIME)
endif
ifneq ($(filter documents,$(MAKECMDGOALS)),)
# The paper describes the full design. A custom short sweep cannot fill it.
final_args := --seeds 1 2 3 4 5 --sim-time 60 --evidence
endif
analysis: args := $(checkpoint_args)
final-analysis: args := $(final_args)
demo: args := --seeds 1 --sim-time $(SIM_TIME)
analysis final-analysis demo:
	$(PY) analysis/plot.py --results "$(root)" --matrix $(matrix) $(args)

documents:
	mkdir -p "$(root)/documents"
	cp paper/Report.tex "$(root)/Report_10_41047034S.tex"
	cp paper/Team10.tex paper/measures.tex "$(root)/"
	cd "$(root)" && $(TECTONIC) --keep-logs --outdir documents Report_10_41047034S.tex
	cd "$(root)" && $(TECTONIC) --keep-logs --outdir documents Team10.tex

clean:
	rm -rf -- "$(or $(RESULTS),results)"
