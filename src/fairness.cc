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
//   * uniform pacing (--pacing), required for experiments containing BBR
//
// Outputs (per run directory):
//   flows.csv     one row per flow: algo, delay, tx/rx bytes, goodput, loss, mean delay
//   meta.csv      one row: full config echo + Jain index over per-flow goodputs
//   cwnd-f<k>.csv congestion window trace (bytes vs time)
//   rtt-f<k>.csv  smoothed socket RTT estimate (ms vs time)
//   inflight-f<k>.csv and queue.csv: TCP bytes in flight and root queue packets at 10 ms
//
// Build & run (from the final repo root):
//   make build            # copies to $(NS3_DIR)/scratch/fairness.cc and builds
//   make smoke            # 20 s sanity run into results/smoke/
//   make sweep            # full checkpoint matrix into results/sweep/
//
// ns-3.48. Never edit inside ns-3/ - the Makefile copies this file in.

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <sstream>
#include <stdexcept>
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

constexpr int MAX_FLOWS = 8;
constexpr uint32_t MSS = 1448; // MTU 1500 minus IPv4 + TCP with timestamps
constexpr uint32_t DEVICE_QUEUE_PKTS = 1;
constexpr uint32_t SAMPLE_MS = 10;
constexpr int64_t JITTER_STREAM = 100;
constexpr uint32_t BBR_STREAM_BASE = 4;

std::vector<std::string>
Split(const std::string& s)
{
    if (s.empty() || s.back() == ',')
    {
        throw std::invalid_argument("empty list element in '" + s + "'");
    }
    std::vector<std::string> out;
    std::stringstream ss(s);
    std::string item;
    while (std::getline(ss, item, ','))
    {
        if (item.empty())
        {
            throw std::invalid_argument("empty list element in '" + s + "'");
        }
        out.push_back(item);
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

DataRate
ReadRate(const std::string& value)
{
    // Reject missing or malformed numeric prefixes before ns-3 parses the unit.
    const auto number = value.substr(0, value.find_first_not_of("0123456789."));
    double amount = 0;
    std::istringstream prefix(number);
    std::istringstream input(value);
    DataRate rate;
    if (!(prefix >> amount) || !prefix.eof() || !std::isfinite(amount) || amount <= 0 ||
        !(input >> rate) || rate.GetBitRate() == 0)
    {
        throw std::invalid_argument("invalid or zero data rate '" + value + "'");
    }
    return rate;
}

std::ofstream
OpenCsv(const std::filesystem::path& path, const char* header)
{
    std::ofstream out;
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out.open(path);
    out << std::setprecision(12) << header << '\n';
    return out;
}

struct Flow
{
    Ptr<PacketSink> sink;
    Time start;
    uint64_t payloadBytes = 0;
    uint64_t appTxBytes = 0;
    uint32_t inFlight = 0;
    std::ofstream cwndFile;
    std::ofstream rttFile;
    std::ofstream inflightFile;

    void AppTx(Ptr<const Packet> packet)
    {
        appTxBytes += packet->GetSize();
    }

    void CwndChanged(uint32_t, uint32_t bytes)
    {
        cwndFile << Simulator::Now().GetSeconds() << ',' << bytes << '\n';
    }

    void RttChanged(Time, Time rtt)
    {
        rttFile << Simulator::Now().GetSeconds() << ',' << rtt.GetSeconds() * 1000 << '\n';
    }

    void InflightChanged(uint32_t, uint32_t bytes)
    {
        inFlight = bytes;
    }

    void Attach(Ptr<SourceApplication> source, TypeId expected, uint32_t i)
    {
        auto socket = source->GetSocket();
        PointerValue cc;
        if (!socket || !socket->GetAttributeFailSafe("CongestionOps", cc) || !cc.GetObject() ||
            cc.GetObject()->GetInstanceTypeId() != expected)
        {
            throw std::runtime_error("unexpected TCP congestion control on flow " + std::to_string(i));
        }
        if (auto bbr = cc.Get<TcpBbr>())
        {
            // TcpBbr defaults every socket to stream 4. Give each flow its own stream.
            bbr->SetStream(BBR_STREAM_BASE + i);
        }
        if (!socket->TraceConnectWithoutContext("CongestionWindow",
                                                MakeCallback(&Flow::CwndChanged, this)) ||
            !socket->TraceConnectWithoutContext("RTT", MakeCallback(&Flow::RttChanged, this)) ||
            !socket->TraceConnectWithoutContext("BytesInFlight",
                                                MakeCallback(&Flow::InflightChanged, this)))
        {
            throw std::runtime_error("cannot attach TCP traces to flow " + std::to_string(i));
        }
    }
};

} // namespace

int
main(int argc, char* argv[])
try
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
    double bufferBdp = 1.0;                    // both root queues, multiples of max-RTT BDP
    bool pacing = true;
    std::string onRate = "10Mbps";             // per-flow sending rate while ON
    double onTimeS = 2.0;
    double offTimeS = 2.0;
    double simTime = 60.0;
    double warmup = 1.0;                       // earliest app start and goodput window start
    double startJitterMs = 0.0;
    int seed = 1;
    std::string outDir = ".";
    std::string tag = "run";

    CommandLine cmd(__FILE__);
    // ns-3's default string parser uses operator>> and silently stops at spaces.
    // In particular, a quoted --outDir must never write into a truncated path.
    auto addString = [&cmd](const char* name, const char* help, std::string& dest) {
        cmd.AddValue(name, help, Callback<bool, const std::string&>([&dest](const std::string& s) {
                         dest = s;
                         return !s.empty();
                     }), dest);
    };
    cmd.AddValue("flows", "number of sender/receiver pairs", flows);
    addString("algos", "per-flow CC algorithms, comma separated", algos);
    addString("delaysMs", "per-flow access link delay in ms, comma separated", delaysMs);
    addString("qdisc", "bottleneck queue discipline: fifo | fqcodel", qdisc);
    addString("traffic", "traffic model: bulk | onoff", traffic);
    addString("bottleneckBw", "bottleneck link data rate", bottleneckBw);
    cmd.AddValue("bottleneckDelayMs", "per-direction bottleneck link delay", bottleneckDelayMs);
    addString("accessBw", "access link data rate", accessBw);
    cmd.AddValue("bufferBdp", "root queue cap in multiples of max-RTT BDP", bufferBdp);
    cmd.AddValue("pacing", "enable pacing for all flows (required with BBR)", pacing);
    addString("onRate", "on/off model: sending rate while ON", onRate);
    cmd.AddValue("onTimeS", "on/off model: ON duration", onTimeS);
    cmd.AddValue("offTimeS", "on/off model: OFF duration", offTimeS);
    cmd.AddValue("simTime", "total simulation time in s", simTime);
    cmd.AddValue("warmup", "start of the common goodput window in s", warmup);
    cmd.AddValue("startJitterMs", "independent uniform source start jitter from 0 to J ms", startJitterMs);
    cmd.AddValue("seed", "positive ns-3 RNG run number", seed);
    addString("outDir", "output directory", outDir);
    addString("tag", "run tag used in the meta row", tag);
    cmd.Parse(argc, argv);

    if (flows < 1 || flows > MAX_FLOWS || seed < 1)
    {
        throw std::invalid_argument("--flows must be in [1,8] and --seed must be positive");
    }
    if ((traffic != "bulk" && traffic != "onoff") || (qdisc != "fifo" && qdisc != "fqcodel"))
    {
        throw std::invalid_argument("choose --traffic=bulk|onoff and --qdisc=fifo|fqcodel");
    }
    if (tag.empty() || tag.find_first_of(",\"\r\n") != std::string::npos)
    {
        throw std::invalid_argument("use a non-empty tag without commas, quotes or line breaks");
    }
    if (!std::isfinite(bottleneckDelayMs) || bottleneckDelayMs < 0 ||
        !std::isfinite(bufferBdp) || bufferBdp <= 0 || !std::isfinite(onTimeS) || onTimeS <= 0 ||
        !std::isfinite(offTimeS) || offTimeS < 0 || !std::isfinite(startJitterMs) || startJitterMs < 0)
    {
        throw std::invalid_argument("invalid delay, buffer multiplier, on/off duration or jitter");
    }
    const auto bottleRate = ReadRate(bottleneckBw);
    const auto accessRate = ReadRate(accessBw);
    const auto sourceRate = ReadRate(onRate);
    // OnOff starts OFF after connection; allow every source to reach its first ON phase.
    const double phase = traffic == "onoff" ? (onTimeS + offTimeS) / flows : 0;
    const double windowS = simTime - 1.0 - warmup;
    if (!std::isfinite(warmup) || warmup < 0 || !std::isfinite(simTime) ||
        simTime >= Time::Max().GetSeconds() ||
        windowS <= phase * (flows - 1) + startJitterMs / 1000 + (traffic == "onoff" ? offTimeS : 0))
    {
        throw std::invalid_argument("allow time after warmup, staggering, jitter and before the 1 s drain");
    }

    const std::map<std::string, TypeId> algorithms = {{"reno", TcpNewReno::GetTypeId()},
                                                       {"cubic", TcpCubic::GetTypeId()},
                                                       {"bbr", TcpBbr::GetTypeId()}};
    auto algoList = Split(algos);
    auto delayList = Split(delaysMs);
    const size_t algorithmCount = algoList.size();
    const size_t count = static_cast<size_t>(flows);
    for (size_t i = algorithmCount; i < count; ++i)
    {
        algoList.push_back(algoList[i % algorithmCount]);
    }
    algoList.resize(count);
    delayList.resize(count, delayList.back());
    std::vector<double> accessMs(flows);
    for (int i = 0; i < flows; ++i)
    {
        if (!algorithms.count(algoList[i]) || (!pacing && algoList[i] == "bbr"))
        {
            throw std::invalid_argument("choose reno|cubic|bbr; BBR requires --pacing=true");
        }
        std::istringstream delay(delayList[i]);
        if (!(delay >> accessMs[i]) || !delay.eof() || !std::isfinite(accessMs[i]) || accessMs[i] < 0)
        {
            throw std::invalid_argument("invalid --delaysMs element '" + delayList[i] + "'");
        }
    }

    // Size both root queues to the same maximum propagation RTT, rounding only once.
    const double maxAccessMs = *std::max_element(accessMs.begin(), accessMs.end());
    const double maxRttS = 2 * (2 * maxAccessMs + bottleneckDelayMs) / 1000;
    const double bdp = (bottleRate.GetBitRate() / 8.0) * maxRttS / MSS;
    if (bdp <= 0 || bdp > std::numeric_limits<uint32_t>::max() ||
        bdp * bufferBdp > std::numeric_limits<uint32_t>::max())
    {
        throw std::invalid_argument("invalid BDP or queue capacity");
    }
    const auto bdpPkts = static_cast<uint32_t>(std::ceil(bdp));
    const auto queuePkts = static_cast<uint32_t>(std::ceil(bufferBdp * bdp));

    RngSeedManager::SetSeed(1);
    RngSeedManager::SetRun(seed);
    auto jitter = CreateObject<UniformRandomVariable>();
    jitter->SetStream(JITTER_STREAM);
    // TcpBbr::InitPacingRate forces pacing, hence the explicit check above.
    Config::SetDefault("ns3::TcpSocketState::EnablePacing", BooleanValue(pacing));
    Config::SetDefault("ns3::TcpSocket::SegmentSize", UintegerValue(MSS));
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

    // Configure each sender before its socket is created.
    for (int i = 0; i < flows; ++i)
    {
        senders.Get(i)->GetObject<TcpL4Protocol>()->SetAttribute(
            "SocketType",
            TypeIdValue(algorithms.at(algoList[i])));
    }

    PointToPointHelper access;
    access.SetDeviceAttribute("DataRate", DataRateValue(accessRate));
    PointToPointHelper bottle;
    bottle.SetDeviceAttribute("DataRate", DataRateValue(bottleRate));
    bottle.SetChannelAttribute("Delay", TimeValue(Seconds(bottleneckDelayMs / 1000)));
    // Keep the device FIFO below traffic control small, so it cannot mask the root qdisc.
    bottle.SetQueue("ns3::DropTailQueue",
                    "MaxSize",
                    QueueSizeValue(QueueSize(QueueSizeUnit::PACKETS, DEVICE_QUEUE_PKTS)));

    Ipv4AddressHelper address;
    address.SetBase("10.1.0.0", "255.255.255.0");
    std::vector<Ipv4Address> rxAddr(flows);

    for (int i = 0; i < flows; ++i)
    {
        // Set both access links to the same delay, including fractional milliseconds.
        access.SetChannelAttribute("Delay", TimeValue(Seconds(accessMs[i] / 1000)));
        address.Assign(access.Install(senders.Get(i), routerL));
        address.NewNetwork();

        auto right = address.Assign(access.Install(routerR, receivers.Get(i)));
        rxAddr[i] = right.GetAddress(1);
        address.NewNetwork();
    }

    auto bottleLink = bottle.Install(routerL, routerR);
    // Install on the forward bottleneck before IP assigns a default qdisc.
    TrafficControlHelper tch;
    tch.SetRootQueueDisc(qdisc == "fifo" ? "ns3::FifoQueueDisc" : "ns3::FqCoDelQueueDisc",
                         "MaxSize",
                         QueueSizeValue(QueueSize(QueueSizeUnit::PACKETS, queuePkts)));
    auto root = tch.Install(bottleLink.Get(0)).Get(0);

    address.SetBase("10.0.0.0", "255.255.255.0");
    address.Assign(bottleLink);
    Ipv4GlobalRoutingHelper::PopulateRoutingTables();

    // ------------------------------------------------------------------
    // Applications
    // ------------------------------------------------------------------
    const auto dir = std::filesystem::path(outDir);
    std::filesystem::create_directories(dir);
    std::vector<Flow> records(flows);
    const Time cutoff = Seconds(simTime - 1);
    const Time stop = Seconds(simTime);
    for (int i = 0; i < flows; ++i)
    {
        auto& rec = records[i];
        const auto suffix = "-f" + std::to_string(i) + ".csv";
        rec.cwndFile = OpenCsv(dir / ("cwnd" + suffix), "t,cwnd_bytes");
        rec.rttFile = OpenCsv(dir / ("rtt" + suffix), "t,rtt_ms");
        rec.inflightFile = OpenCsv(dir / ("inflight" + suffix), "t,inflight_bytes");

        const uint16_t port = 9000 + i;
        PacketSinkHelper sinkHelper("ns3::TcpSocketFactory",
                                    InetSocketAddress(Ipv4Address::GetAny(), port));
        auto sink = sinkHelper.Install(receivers.Get(i));
        sink.Start(Seconds(warmup));
        sink.Stop(stop);
        rec.sink = DynamicCast<PacketSink>(sink.Get(0));

        Address remote(InetSocketAddress(rxAddr[i], port));
        ApplicationContainer app;
        if (traffic == "bulk")
        {
            BulkSendHelper bulk("ns3::TcpSocketFactory", remote);
            bulk.SetAttribute("SendSize", UintegerValue(MSS));
            bulk.SetAttribute("MaxBytes", UintegerValue(0));
            app = bulk.Install(senders.Get(i));
        }
        else
        {
            OnOffHelper onoff("ns3::TcpSocketFactory", remote);
            onoff.SetConstantRate(sourceRate, MSS);
            onoff.SetAttribute("OnTime",
                               PointerValue(CreateObjectWithAttributes<ConstantRandomVariable>(
                                   "Constant", DoubleValue(onTimeS))));
            onoff.SetAttribute("OffTime",
                               PointerValue(CreateObjectWithAttributes<ConstantRandomVariable>(
                                   "Constant", DoubleValue(offTimeS))));
            app = onoff.Install(senders.Get(i));
        }
        const double offset = startJitterMs > 0 ? jitter->GetValue(0, startJitterMs) / 1000 : 0;
        rec.start = Seconds(warmup + phase * i + offset);
        app.Start(rec.start);
        app.Stop(cutoff);
        auto source = DynamicCast<SourceApplication>(app.Get(0));
        if (!source->TraceConnectWithoutContext("Tx", MakeCallback(&Flow::AppTx, &rec)))
        {
            throw std::runtime_error("cannot trace application writes");
        }
        // SourceApplication creates its socket at startup. Attach before the first ACK.
        Simulator::Schedule(rec.start + TimeStep(1), &Flow::Attach, &rec, source,
                            algorithms.at(algoList[i]), i);
    }

    // ------------------------------------------------------------------
    // Instrumentation
    // ------------------------------------------------------------------
    FlowMonitorHelper fmh;
    auto monitor = fmh.InstallAll();
    auto queueFile = OpenCsv(dir / "queue.csv", "t,queue_pkts");
    std::function<void()> sample = [&]() {
        const Time now = Simulator::Now();
        queueFile << now.GetSeconds() << ',' << root->GetNPackets() << '\n';
        for (auto& rec : records)
        {
            rec.inflightFile << now.GetSeconds() << ',' << rec.inFlight << '\n';
        }
        if (now + MilliSeconds(SAMPLE_MS) < stop)
        {
            Simulator::Schedule(MilliSeconds(SAMPLE_MS), sample);
        }
    };
    Simulator::ScheduleNow(sample);

    // Sinks start empty at warmup. Record delivered TCP payload for the same
    // [warmup, cutoff) interval for all flows, including idle time and jitter.
    Simulator::Schedule(cutoff, [&]() {
        for (auto& rec : records)
        {
            rec.payloadBytes = rec.sink->GetTotalRx();
        }
    });
    Simulator::Stop(stop);
    Simulator::Run();

    // FlowMonitor includes headers, retransmissions and control traffic. Keep
    // these IP diagnostics separate from goodput, allowing 1 s for draining.
    // TCP can still have queued data at stop; do not mark all pending packets lost.
    monitor->CheckForLostPackets();
    auto classifier = DynamicCast<Ipv4FlowClassifier>(fmh.GetClassifier());
    std::vector<const FlowMonitor::FlowStats*> stats(flows, nullptr);
    for (const auto& [id, st] : monitor->GetFlowStats())
    {
        const auto tuple = classifier->FindFlow(id);
        const int i = static_cast<int>(tuple.destinationPort) - 9000;
        if (tuple.protocol == 6 && i >= 0 && i < flows && tuple.destinationAddress == rxAddr[i])
        {
            stats[i] = &st;
        }
    }

    queueFile.close();
    auto fc = OpenCsv(dir / "flows.csv",
                      "flow,algo,accessMs,rttApproxMs,txBytes,rxBytes,goodputMbps,lossPct,meanDelayMs,"
                      "payloadBytes,txPackets,rxPackets,lostPackets,pacingEnabled,startS,appTxBytes,"
                      "payloadBytesAfterDrain");
    double sum = 0;
    double sumSq = 0;
    std::cout << "== " << tag << " ==\n";
    for (int i = 0; i < flows; ++i)
    {
        auto& rec = records[i];
        rec.cwndFile.close();
        rec.rttFile.close();
        rec.inflightFile.close();
        if (!stats[i] || !stats[i]->txPackets)
        {
            throw std::runtime_error("missing forward IP counters for flow " + std::to_string(i));
        }
        const auto& st = *stats[i];
        const double rtt = 2 * (2 * accessMs[i] + bottleneckDelayMs);
        const double goodput = rec.payloadBytes * 8.0 / windowS / 1e6;
        const double loss = 100.0 * st.lostPackets / st.txPackets;
        const double delay = st.rxPackets ? st.delaySum.GetSeconds() * 1000 / st.rxPackets : 0;
        fc << i << ',' << algoList[i] << ',' << accessMs[i] << ',' << rtt << ','
           << st.txBytes << ',' << st.rxBytes << ',' << goodput << ',' << loss << ',' << delay
           << ',' << rec.payloadBytes << ',' << st.txPackets << ',' << st.rxPackets << ','
           << st.lostPackets << ',' << pacing << ',' << rec.start.GetSeconds() << ','
           << rec.appTxBytes << ',' << rec.sink->GetTotalRx() << '\n';
        sum += goodput;
        sumSq += goodput * goodput;
        std::cout << "  flow" << i << " (" << algoList[i] << ", " << rtt << " ms RTT): "
                  << goodput << " Mbps, loss " << loss << "%\n";
    }
    fc.close();
    Simulator::Destroy();
    if (sumSq == 0)
    {
        throw std::runtime_error("no payload delivered in measurement window; Jain index undefined");
    }
    const double jain = sum * sum / (flows * sumSq);
    auto mc = OpenCsv(dir / "meta.csv",
                      "tag,flows,algos,qdisc,traffic,pacing,onRate,onS,offS,phaseS,bottleneckBw,"
                      "bottleneckDelayMs,accessBw,bufferBdp,queuePkts,bdpPkts,simTime,seed,jain,"
                      "warmup,windowS,delaysMs,segmentBytes,deviceQueuePkts,startJitterMs,sampleIntervalMs");
    mc << tag << ',' << flows << ',' << Join(algoList, '+') << ',' << qdisc << ',' << traffic << ','
       << pacing << ',' << onRate << ',' << onTimeS << ',' << offTimeS << ',' << phase << ','
       << bottleneckBw << ',' << bottleneckDelayMs << ',' << accessBw << ',' << bufferBdp << ','
       << queuePkts << ',' << bdpPkts << ',' << simTime << ',' << seed << ',' << jain << ','
       << warmup << ',' << windowS << ',' << Join(delayList, '+') << ',' << MSS << ','
       << DEVICE_QUEUE_PKTS << ',' << startJitterMs << ',' << SAMPLE_MS << '\n';
    mc.close();
    std::cout << "  jain = " << jain << '\n';
    return 0;
}
catch (const std::exception& e)
{
    std::cerr << "fairness: " << e.what() << '\n';
    return 1;
}
