// Final project (Group 10) - TCP RTT fairness on a shared bottleneck
//
// Dumbbell topology, N sender/receiver pairs over one 10 Mbps bottleneck:
//
//   S0 --d0-- \                      / --d0-- R0
//   S1 --d1--  L ===== 10 Mbps ===== R  --d1-- R1
//   S2 --d2-- /  (fifo | fqcodel)    \ --d2-- R2
//
//   * per-flow access delay d_i on BOTH sides, so RTT_i = 2*(2*d_i + d_bottle)
//     d = 5/10/20 ms  ->  RTT ~ 22/42/82 ms
//   * per-flow congestion control: reno | cubic | bbr (ns-3.48 ships BBRv1)
//   * traffic model: greedy bulk (BulkSend) or on/off (OnOffApplication)
//   * pacing can be switched on/off for all flows (--pacing)
//
// Outputs (per run directory):
//   flows.csv     one row per flow: algo, delay, tx/rx bytes, goodput, loss, mean delay
//   meta.csv      one row: full config echo + Jain index over per-flow goodputs
//   cwnd-f<k>.csv congestion window trace (bytes vs time)
//   rtt-f<k>.csv  socket RTT estimate trace (ms vs time)
//
// Build & run (from the final repo root):
//   make build            # copies to $(NS3_DIR)/scratch/fairness.cc and builds
//   make smoke            # 20 s sanity run into results/smoke/
//   make sweep            # full checkpoint matrix into results/sweep/
//
// ns-3.48, C++17. Never edit inside ns-3/ - the Makefile copies this file in.

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "ns3/applications-module.h"
#include "ns3/core-module.h"
#include "ns3/flow-monitor-module.h"
#include "ns3/internet-module.h"
#include "ns3/network-module.h"
#include "ns3/point-to-point-module.h"
#include "ns3/traffic-control-module.h"

using namespace ns3;

namespace
{

std::vector<std::string>
Split(const std::string& s, char sep)
{
    std::vector<std::string> out;
    std::stringstream ss(s);
    std::string item;
    while (std::getline(ss, item, sep))
    {
        if (!item.empty())
        {
            out.push_back(item);
        }
    }
    return out;
}

std::string
Join(const std::vector<std::string>& v, char sep)
{
    std::string out;
    for (size_t i = 0; i < v.size(); i++)
    {
        if (i)
        {
            out += sep;
        }
        out += v[i];
    }
    return out;
}

// Tracers: one output stream per flow, opened by main before connecting.
constexpr int MAX_FLOWS = 8;
std::ofstream g_cwndFile[MAX_FLOWS];
std::ofstream g_rttFile[MAX_FLOWS];

void
CwndTracer(uint32_t flow, uint32_t oldCwnd, uint32_t newCwnd)
{
    if (g_cwndFile[flow].is_open())
    {
        g_cwndFile[flow] << Simulator::Now().GetSeconds() << "," << newCwnd << "\n";
    }
}

void
RttTracer(uint32_t flow, Time oldRtt, Time newRtt)
{
    if (g_rttFile[flow].is_open())
    {
        g_rttFile[flow] << Simulator::Now().GetSeconds() << ","
                        << newRtt.GetDouble() / 1e6 << "\n";
    }
}

} // namespace

int
main(int argc, char* argv[])
{
    // ------------------------------------------------------------------
    // Parameters
    // ------------------------------------------------------------------
    int flows = 3;
    std::string algos = "bbr,bbr,bbr";        // per-flow CC, cycled if shorter
    std::string delaysMs = "5,10,20";          // per-flow access delay, both sides
    std::string qdisc = "fifo";                // fifo | fqcodel
    std::string traffic = "bulk";              // bulk | onoff
    std::string bottleneckBw = "10Mbps";
    double bottleneckDelayMs = 1.0;
    std::string accessBw = "100Mbps";
    double bufferBdp = 1.0;                    // fifo queue size, multiples of max-RTT BDP
    bool pacing = true;
    std::string onRate = "10Mbps";             // per-flow sending rate while ON
    double onTimeS = 2.0;
    double offTimeS = 2.0;
    double simTime = 60.0;
    double warmup = 1.0;                       // apps start at warmup; goodput window follows
    int seed = 1;
    std::string outDir = ".";
    std::string tag = "run";

    CommandLine cmd(__FILE__);
    cmd.AddValue("flows", "number of sender/receiver pairs", flows);
    cmd.AddValue("algos", "per-flow CC algorithms, comma separated", algos);
    cmd.AddValue("delaysMs", "per-flow access link delay in ms, comma separated", delaysMs);
    cmd.AddValue("qdisc", "bottleneck queue discipline: fifo | fqcodel", qdisc);
    cmd.AddValue("traffic", "traffic model: bulk | onoff", traffic);
    cmd.AddValue("bottleneckBw", "bottleneck link data rate", bottleneckBw);
    cmd.AddValue("bottleneckDelayMs", "per-direction bottleneck link delay", bottleneckDelayMs);
    cmd.AddValue("accessBw", "access link data rate", accessBw);
    cmd.AddValue("bufferBdp", "fifo buffer size in multiples of max-RTT BDP", bufferBdp);
    cmd.AddValue("pacing", "enable pacing for all flows", pacing);
    cmd.AddValue("onRate", "on/off model: sending rate while ON", onRate);
    cmd.AddValue("onTimeS", "on/off model: ON duration", onTimeS);
    cmd.AddValue("offTimeS", "on/off model: OFF duration", offTimeS);
    cmd.AddValue("simTime", "total simulation time in s", simTime);
    cmd.AddValue("warmup", "application start time in s", warmup);
    cmd.AddValue("seed", "RngRun seed (echoed to meta.csv)", seed);
    cmd.AddValue("outDir", "output directory", outDir);
    cmd.AddValue("tag", "run tag used in the meta row", tag);
    cmd.Parse(argc, argv);

    flows = std::min(flows, MAX_FLOWS);
    if (flows < 1)
    {
        std::cerr << "--flows must be in [1," << MAX_FLOWS << "]\n";
        return 1;
    }

    auto algoList = Split(algos, ',');
    auto delayList = Split(delaysMs, ',');
    for (size_t i = algoList.size(); i < (size_t)flows; i++)
    {
        algoList.push_back(algoList[i % algoList.size()]);
    }
    while (delayList.size() < (size_t)flows)
    {
        delayList.push_back(delayList.back());
    }

    GlobalValue::Bind("RngRun", UintegerValue(seed));
    // ns-3.48 pacing knob lives on TcpSocketState ("EnablePacing", default false).
    // BBR force-enables it for itself (tcp-bbr.cc "BBR must use pacing");
    // Reno/CUBIC get a Linux-style cwnd/srtt x1.2 rate from TcpSocketBase::UpdatePacingRate,
    // so uniform pacing is well-defined for all three algorithms.
    Config::SetDefault("ns3::TcpSocketState::EnablePacing", BooleanValue(pacing));
    // Large socket buffers so the 10 Mbps bottleneck, not the endpoints, is the limit.
    Config::SetDefault("ns3::TcpSocket::SndBufSize", UintegerValue(4 << 20));
    Config::SetDefault("ns3::TcpSocket::RcvBufSize", UintegerValue(4 << 20));

    // ------------------------------------------------------------------
    // Topology
    // ------------------------------------------------------------------
    NodeContainer senders;
    NodeContainer receivers;
    senders.Create(flows);
    receivers.Create(flows);
    Ptr<Node> routerL = CreateObject<Node>();
    Ptr<Node> routerR = CreateObject<Node>();

    InternetStackHelper stack;
    stack.Install(senders);
    stack.Install(receivers);
    stack.Install(routerL);
    stack.Install(routerR);

    // Per-flow CC, configured per sender node before any socket exists.
    for (int i = 0; i < flows; i++)
    {
        std::string tid;
        if (algoList[i] == "reno")
        {
            tid = "ns3::TcpNewReno";
        }
        else if (algoList[i] == "cubic")
        {
            tid = "ns3::TcpCubic";
        }
        else if (algoList[i] == "bbr")
        {
            tid = "ns3::TcpBbr";
        }
        else
        {
            std::cerr << "unknown algorithm \"" << algoList[i] << "\" (reno|cubic|bbr)\n";
            return 1;
        }
        Config::Set("/NodeList/" + std::to_string(senders.Get(i)->GetId()) +
                        "/$ns3::TcpL4Protocol/SocketType",
                    TypeIdValue(TypeId::LookupByName(tid)));
    }

    PointToPointHelper access;
    access.SetDeviceAttribute("DataRate", StringValue(accessBw));
    PointToPointHelper bottle;
    bottle.SetDeviceAttribute("DataRate", StringValue(bottleneckBw));
    bottle.SetChannelAttribute("Delay", StringValue(std::to_string(bottleneckDelayMs) + "ms"));

    Ipv4AddressHelper address;
    address.SetBase("10.1.0.0", "255.255.255.0");
    std::vector<Ipv4Address> rxAddr(flows);

    for (int i = 0; i < flows; i++)
    {
        access.SetChannelAttribute("Delay",
                                   StringValue(delayList[i] + "ms"));
        auto left = access.Install(senders.Get(i), routerL);
        address.Assign(left);
        address.NewNetwork();

        access.SetChannelAttribute("Delay", StringValue(delayList[i] + "ms"));
        auto right = access.Install(routerR, receivers.Get(i));
        auto ifRight = address.Assign(right);
        rxAddr[i] = ifRight.GetAddress(1);
        address.NewNetwork();
    }

    auto bottleLink = bottle.Install(routerL, routerR);

    // Bottleneck queue discipline + BDP-sized fifo buffer.
    // BDP uses the max-RTT flow so every flow's window fits once.
    // NOTE: install BEFORE address.Assign - a device with IP already has
    // a default root queue disc and refuses a second one.
    double maxAccessMs = 0;
    for (auto& d : delayList)
    {
        maxAccessMs = std::max(maxAccessMs, std::stod(d));
    }
    double maxRttS = 2 * (2 * maxAccessMs + bottleneckDelayMs) / 1000.0;
    uint32_t bdpPkts = (uint32_t)std::ceil(
        (DataRate(bottleneckBw).GetBitRate() / 8.0) * maxRttS / 1448.0);
    uint32_t queuePkts = (uint32_t)std::ceil(bufferBdp * bdpPkts);

    TrafficControlHelper tch;
    if (qdisc == "fifo")
    {
        tch.SetRootQueueDisc("ns3::PfifoFastQueueDisc",
                             "MaxSize",
                             QueueSizeValue(QueueSize(QueueSizeUnit::PACKETS, queuePkts)));
    }
    else if (qdisc == "fqcodel")
    {
        tch.SetRootQueueDisc("ns3::FqCoDelQueueDisc");
    }
    else
    {
        std::cerr << "unknown qdisc \"" << qdisc << "\" (fifo|fqcodel)\n";
        return 1;
    }
    tch.Install(bottleLink.Get(0));

    address.SetBase("10.0.0.0", "255.255.255.0");
    address.Assign(bottleLink);

    Ipv4GlobalRoutingHelper::PopulateRoutingTables();

    // ------------------------------------------------------------------
    // Applications
    // ------------------------------------------------------------------
    double phase = (onTimeS + offTimeS) / flows; // stagger on/off phases
    for (int i = 0; i < flows; i++)
    {
        uint16_t port = 9000 + i;
        Address sinkLocal(InetSocketAddress(Ipv4Address::GetAny(), port));
        PacketSinkHelper sinkHelper("ns3::TcpSocketFactory", sinkLocal);
        auto sink = sinkHelper.Install(receivers.Get(i));
        sink.Start(Seconds(warmup));
        sink.Stop(Seconds(simTime));

        Address remote(InetSocketAddress(rxAddr[i], port));
        double startOffset = (traffic == "onoff") ? phase * i : 0;
        if (traffic == "bulk")
        {
            BulkSendHelper bulk("ns3::TcpSocketFactory", remote);
            bulk.SetAttribute("SendSize", UintegerValue(1400));
            bulk.SetAttribute("MaxBytes", UintegerValue(0));
            auto app = bulk.Install(senders.Get(i));
            app.Start(Seconds(warmup));
            app.Stop(Seconds(simTime - 1.0));
        }
        else
        {
            OnOffHelper onoff("ns3::TcpSocketFactory", remote);
            onoff.SetConstantRate(DataRate(onRate), 1400);
            onoff.SetAttribute(
                "OnTime",
                StringValue("ns3::ConstantRandomVariable[Constant=" + std::to_string(onTimeS) + "]"));
            onoff.SetAttribute(
                "OffTime",
                StringValue("ns3::ConstantRandomVariable[Constant=" + std::to_string(offTimeS) + "]"));
            auto app = onoff.Install(senders.Get(i));
            app.Start(Seconds(warmup + startOffset));
            app.Stop(Seconds(simTime - 1.0));
        }
    }

    // ------------------------------------------------------------------
    // Instrumentation
    // ------------------------------------------------------------------
    auto dir = std::filesystem::path(outDir);
    std::filesystem::create_directories(dir);

    for (int i = 0; i < flows; i++)
    {
        g_cwndFile[i].open(dir / ("cwnd-f" + std::to_string(i) + ".csv"));
        g_rttFile[i].open(dir / ("rtt-f" + std::to_string(i) + ".csv"));
        g_cwndFile[i] << "t,cwnd_bytes\n";
        g_rttFile[i] << "t,rtt_ms\n";
    }
    double traceAt = warmup + (traffic == "onoff" ? phase * (flows - 1) : 0) + 0.5;
    Simulator::Schedule(Seconds(traceAt), [&]() {
        for (int i = 0; i < flows; i++)
        {
            std::string base = "/NodeList/" + std::to_string(senders.Get(i)->GetId()) +
                               "/$ns3::TcpL4Protocol/SocketList/0/";
            Config::ConnectWithoutContext(base + "CongestionWindow",
                                         MakeBoundCallback(&CwndTracer, i));
            Config::ConnectWithoutContext(base + "RTT",
                                         MakeBoundCallback(&RttTracer, i));
        }
    });

    FlowMonitorHelper fmh;
    Ptr<FlowMonitor> monitor = fmh.InstallAll();

    double windowS = simTime - 1.0 - warmup; // apps stop at simTime - 1
    struct Row
    {
        int flow;
        std::string algo;
        double delayMs;
        uint64_t txBytes;
        uint64_t rxBytes;
        double goodputMbps;
        uint32_t lostPct;
        double meanDelayMs;
    };
    std::vector<Row> rows;

    auto dump = [&]() {
        monitor->CheckForLostPackets();
        auto classifier = DynamicCast<Ipv4FlowClassifier>(fmh.GetClassifier());
        for (auto& [flowId, st] : monitor->GetFlowStats())
        {
            auto meta = classifier->FindFlow(flowId);
            int idx = -1;
            for (int i = 0; i < flows; i++)
            {
                if (meta.destinationAddress == rxAddr[i])
                {
                    idx = i;
                    break;
                }
            }
            if (idx < 0)
            {
                continue;
            }
            Row r;
            r.flow = idx;
            r.algo = algoList[idx];
            r.delayMs = std::stod(delayList[idx]);
            r.txBytes = st.txBytes;
            r.rxBytes = st.rxBytes;
            r.goodputMbps = st.rxBytes * 8.0 / windowS / 1e6;
            uint32_t total = st.rxPackets + st.lostPackets;
            r.lostPct = total ? 100.0 * st.lostPackets / total : 0;
            r.meanDelayMs = st.rxPackets ? st.delaySum.GetSeconds() * 1000.0 / st.rxPackets : 0;
            rows.push_back(r);
        }
        std::sort(rows.begin(), rows.end(), [](const Row& a, const Row& b) { return a.flow < b.flow; });

        std::ofstream fc(dir / "flows.csv");
        fc << "flow,algo,accessMs,rttApproxMs,txBytes,rxBytes,goodputMbps,lossPct,meanDelayMs\n";
        for (auto& r : rows)
        {
            double rttApprox = 2 * (2 * r.delayMs + bottleneckDelayMs);
            fc << r.flow << "," << r.algo << "," << r.delayMs << "," << rttApprox << ","
               << r.txBytes << "," << r.rxBytes << "," << r.goodputMbps << "," << r.lostPct << ","
               << r.meanDelayMs << "\n";
        }

        double sum = 0, sumSq = 0;
        for (auto& r : rows)
        {
            sum += r.goodputMbps;
            sumSq += r.goodputMbps * r.goodputMbps;
        }
        double jain = (rows.size() && sumSq > 0)
                          ? sum * sum / (rows.size() * sumSq)
                          : 0;

        std::ofstream mc(dir / "meta.csv");
        mc << "tag,flows,algos,qdisc,traffic,pacing,onRate,onS,offS,phaseS,bottleneckBw,"
           << "bottleneckDelayMs,accessBw,bufferBdp,queuePkts,bdpPkts,simTime,seed,jain\n";
        mc << tag << "," << flows << ",\"" << Join(algoList, '+') << "\"," << qdisc << ","
           << traffic << "," << (pacing ? 1 : 0) << ",\"" << onRate << "\"," << onTimeS << ","
           << offTimeS << "," << phase << ",\"" << bottleneckBw << "\"," << bottleneckDelayMs
           << ",\"" << accessBw << "\"," << bufferBdp << "," << queuePkts << "," << bdpPkts << ","
           << simTime << "," << seed << "," << jain << "\n";

        std::cout << "== " << tag << " ==\n";
        for (auto& r : rows)
        {
            std::cout << "  flow" << r.flow << " (" << r.algo << ", " << r.delayMs << "ms): "
                      << r.goodputMbps << " Mbps, loss " << r.lostPct << "%\n";
        }
        std::cout << "  jain = " << jain << "\n";
    };
    Simulator::Schedule(Seconds(simTime), dump);

    Simulator::Stop(Seconds(simTime + 0.5));
    Simulator::Run();
    Simulator::Destroy();
    return 0;
}
