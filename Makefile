# Group 10 final project - TCP RTT fairness experiment orchestration
#
# NS3_DIR can point at any ns-3.48 checkout (e.g. a sibling coursework repo):
#   make build NS3_DIR=/path/to/ns-3
NS3_DIR ?= ns-3
PY ?= uv run python
SEEDS ?= 1 2 3
RESULTS ?= results
PAR ?= 4
SIM_TIME ?= 60

# The scratch binary name carries the build profile suffix; pick whatever exists.
NS3_PROG := $(firstword $(wildcard $(NS3_DIR)/build/scratch/fairness/ns3.48-fairness-*))

.PHONY: build smoke sweep analysis all clean

$(NS3_DIR)/scratch/fairness.cc: src/fairness.cc
	cp src/fairness.cc $@

build: $(NS3_DIR)/scratch/fairness.cc
	cd $(NS3_DIR) && ./ns3 build fairness

smoke: build
	mkdir -p $(RESULTS)/smoke
	cd $(NS3_DIR) && ./ns3 run "fairness --flows=3 --algos=reno,cubic,bbr --qdisc=fifo \
		--traffic=bulk --simTime=20 --seed=1 \
		--outDir=$(abspath $(RESULTS)/smoke) --tag=smoke"

sweep: build
	chmod +x scripts/run-sweep.sh
	./scripts/run-sweep.sh $(NS3_PROG) $(abspath $(RESULTS)/sweep) $(SEEDS) \
		--par $(PAR) --sim-time $(SIM_TIME)

analysis:
	$(PY) analysis/plot.py --results $(RESULTS)

all: sweep analysis

clean:
	rm -rf $(RESULTS)
