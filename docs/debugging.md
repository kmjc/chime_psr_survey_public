# In general
Your first port of call is to run
`pipeline.py -c <path_to_config --status`
That will tell you where the pipeline got to and which jobs failed.

It might be something simple like a TIMEOUT or OOM (out of memory). If this happens regularly adjust the parameters for that particular job. Or adjust the parameters for the command. E.g. if the dedispersion jobs are OOM-ing you can adjust the `gulp`s. 

For further investigation look at the slurm log files corresponding to that particular job. 

They are mostly helpfully named and in obvious places. They all start with `slurm` and contain the job number if you want to search.
One of the exceptions is dedispersion. The output from the brute force dedispersion is included in the main slurm log, but  each `chunk_fdmt.py` command has its own log under the `fdmt_<cdm>` directory.

Due to some initial choices about reproducability and troubleshooting, the pipeline runs by generating a bunch of bash scripts and submitting those to the slurm scheduler at various times and with various dependencies. This means if you want to know what command was run, it will be recorded in a bash script. 
Commands are mostly also echoed to the log files, but I believe there are some gaps.

# Troubleshooting accelsearch META-farm
Troubleshooting the META-farm (https://docs.alliancecan.ca/wiki/META-Farm) which does the fft search is less obvious. `cd` into `fft_farm` and do `module load meta-farm`.
`query.run` tells you some basic information.

## If it just ran out of time or something 
Resubmit the farm. This will overwrite some of the directories, so I usually copy them first. In particular the `TMP` directory, since it records how much time jobs took to run, and the `MISC` directory since resubmitting went horribly wrong once and I needed the info in there
```
cp -r TMP TMP_0
cp -r MISC MISC_0
```
then, based on the number of tasks left resubmit with some appropriate number of jobs `<x>`
```
resubmit.run <x>
```

The farm should then resubmit and things should run as usual.


## If the farm says it's done and there's a slurm `.out` file in the `fft_farm` directory 
This (usually) means that all of the jobs completed but something went wrong during the wrap-up job at the end `final.sh` which sets up and submits the ffa and sifting jobs. Look at the slurm log file to see what happened. It has sometimes timed out on me just because `cedar`'s filesystem froze. Fingers crossed with `fir` this will not be an issue. See where it got to and then you can copy-paste the relevant commands in `final.sh` on the command line.
(Don't forget to include the `touch fft_farm/DONE` at the end - it speeds up the `pipeline.py --status` check A LOT)

You can also comment out the lines in `final.sh` which were successfully completely and then submit `final.sh` to the slurm queue.

The other thing that can go wrong is if all the jobs finished and the resubmit job (which submits `finish.sh`) was in the queue or running when there was a weird crash. In that case just submit `final.sh` to the scheduler

## If lots of tasks legitimately failed and you need to sleuth
First, check you don't have a typo or something weird in your commands. `table.dat` lists all the tasks, look at the first line (or a random one, just don't cat the whole file since it's long!) and check the commands make sense. You can try running it yourself on the command line and seeing if it works.

If everything looks fine, search out the log file for one of the jobs the failed. Here are some notes I have for debugging meta things, mainly where to find stuff:

### Meta numbers
There are a few different numbers floating around and you may need to convert between them. There's some help on this in different sections below.

META farm submits a job array to the scheduler. Each job in that array can be IDed by the main job and the array index, or the individual job number, e.g. job 36378579 is also 36378273_49
Which one is used is mixed and matched. E.g. I think the slurm logs in the OUTPUT directory use 36378579, but the status files (recording the status of each case for that job) in STATUS are of the form `status.49` 

Each of those jobs will run several cases. A case is a line from `table.dat` and the case number is the line number in `table.dat`.


### OUTPUT
OUTPUT contains bunch of files like
```
slurm-<jobid>.out
```
where `jobid` is the actual job id NOT the combo of `<job_array_id>_<number_in_array>`

### STATUS
STATUS has a list of files, one for each job. Each file lists the case number and its status (if it ran)

### results
results contains a bunch of directories of the form
```
<job_array_id>_<number_in_array>
```
e.g. `30677382_400`

and what's under there I determined, in my case it's
```
ACCEL_<zmax>_<job_array_id>_<number_in_array>
```

and my results files are split into sections with lines like:
```
### SURVEYv0_point61_59833_pow_fdp_DM40.459_ACCEL_0
### END
```
(and that would contain the results from SURVEYv0_point61_59833_pow_fdp_DM40.459.dat)

### How do I find which jobs failed?
```
grep -v -e " 0" STATUSES/*
```
ALSO
can do
`list.run`: List all the jobs with their current state for the farm
or
`Status.run -f`: (capital "S") List statuses of all processed cases. With the optional `-f`, the non-zero status lines (if any) will be listed at the end.

This will give you the case number for failed jobs

### What results file do I look in for DM x ?
So grepping through all the results files takes FOREVER
Instead I recommend:
grepping for the DM in table.dat to get the task number e.g. `50691`
then grepping the STATUSES for that task number
`grep 50691 STATUSES/*`
that'll give you the job in the array, for this example the output was
```
STATUSES/status.26992906_368:50691 0
```
The look in `results/26992906_368/ACCEL_0_26992906_368`  and search for the DM again.

It's a bit roundabout but I believe it's faster.

**I did also write some code (`make_metafarm_conversions.py`) to make a text file which will store all the conversions so you don't need to do this every time.**

### I only have the job id and I need the array job id /vice versa
`seff` it
Or for a list of all of them you can `sacct` the job array ID
```
sacct -j "$(<MISC/jobids)" -o JobID,JobIDRaw -p -n | grep -v batch | grep -v extern
```

### Make a conversion file to easily grep between job id, array id, case, DM
This is not instantaneous since it still involves looking in a lot of files. But if something weird happened and you need to check multiple cases/jobs, it's worth it.
Use `make_metafarm_conversions.py` in `chime_psr_survey_pipeline`
