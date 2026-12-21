# Why is it slow
Finds what holds the host back: CPU, memory, disk or network. Reads only, changes nothing.

## Parameters
- The host. What is slow and since when, if the operator said (a site, a query, everything).

## Steps
Join the reads into as few calls as you can; no interactive programs (`top -bn1`, not `top`).
1. The first look: `uptime` against `nproc`, `free -m`, `vmstat 1 5` (the `r`, `b`, `si`/`so`,
   `wa` and `st` columns), `cat /proc/pressure/*`.
2. CPU: `ps -eo pid,user,pcpu,pmem,etime,args --sort=-pcpu | head -15`. High `st` is the
   hypervisor's neighbours, not this host.
3. Memory: the same sorted by `-pmem`, OOM kills in `dmesg`, per container `docker stats --no-stream`.
4. Disk: `iostat -x 1 3` (install nothing: without it, `/proc/diskstats` and `vmstat`), which
   process writes (`pidstat -d 1 3` or `iotop -b -n 3` when they are there), `df -h` and
   `df -i`, a RAID that rebuilds (`/proc/mdstat`), disk errors in `dmesg`.
5. Network: errors and drops (`ip -s link`), `ss -s`, a full conntrack table
   (`dmesg | grep -i conntrack`), DNS (`time getent hosts <a name>`), `ping` to the gateway.
6. The slow thing itself, when one was named: its log, its slow queries, its worker or
   connection limits, the time of one request (`curl -w '%{time_total}'`).
7. Since when: `sar` when sysstat keeps history, else what started or changed around that
   time (`journalctl --since`, cron jobs, backups, updates).

## Report
The bottleneck with the numbers that show it, what causes it, and what you would do: at once
and for good. When nothing stands out, say so and say what to measure while it is slow. Do
nothing of it unasked.
