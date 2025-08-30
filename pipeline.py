import os
import sys
import subprocess
import argparse
import yaml
import glob
import logging
from collections import defaultdict
import copy
import json
from time import sleep
import numpy as np
from datetime import datetime

from utils import (
    get_coherent_DM_from_fil_name,
    hms_to_hours,
    parse_mem_str,
    DedispersionMethod,
)
from math import ceil

from droptot_downsamp_rfifind_onefile_bash_maker import write_preprocess_sbatch
from fdmt_dedisp_bash_maker import write_dedisp_sbatch, get_dedisp_sbatch_names
from bin2datinf_bash_maker import make_bin2datinf_bash_string
from fft_setup_bash_maker import write_submit_fft_sbatch
from ffa_setup import write_get_ffa_dat_sbatch
from ffa_bash_maker import write_ffa_sbatch
from auto_resubmit_bash_maker import write_auto_resubmit_sbatch
from sifting_bash_maker import write_sifting_sbatch

def handle_exception(exc_type, exc_value, exc_traceback):
    global jobs, submitted_jobs
    datetimestr = f"{datetime.now():%Y-%m-%d_%H:%M:%S}"
    jobs_fname = f"jobs_tmp_{datetimestr}.yaml"
    logging.info(f"Something went wrong, dumping jobs into {jobs_fname}")
    with open(jobs_fname, "w") as f:
        yaml.dump(jobs, f)

    submitted_jobs_fname = "submitted_" + jobs_fname
    logging.info(f"Dumping submitted_jobs into {submitted_jobs_fname}")
    with open(submitted_jobs_fname, "w") as f:
        yaml.dump(submitted_jobs, f)

    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return

    logging.critical(
        "Uncaught exception", exc_info=(exc_type, exc_value, exc_traceback)
    )

sys.excepthook = handle_exception

# need this to avoid NameError when using submit outside of this script
submitted_jobs = {}
jobs = {}

# SAcctError and SAcct classes tweaked (a fair amount) from https://github.com/acorg/slurm-pipeline
class SAcctError(Exception):
    'A problem was found in the output of sacct.'

class SAcct(object):
    """
    Fetch information about job id status from sacct.
    NB: Any memory fields don't function and will mess things up
    as they show up in e.g. <jobId>.batch lines

    @param jobIdsOfInterest: A C{set} of C{int} job ids to retrieve
        accounting information for. (KC: rfom code a list of jobids should be fine too)
    @param fieldNames: A C{list} of C{str} job field names to obtain from
        sacct. If C{None}, C{self.DEFAULT_FIELD_NAMES} will be used. See man
        sacct for the full list of possible field names.

    NOTE that initalizing this class using a list of job numbers will alter that list.
    """

    DEFAULT_FIELD_NAMES = 'JobName,State,Elapsed,Nodelist,NCPUS,ReqMem'

    # NOTE this wipes out jobIdsOfInterest
    def __init__(self, jobIdsOfInterest, fieldNames=None):
        self.fieldNames = (fieldNames or os.environ.get('SP_STATUS_FIELD_NAMES')
                           or self.DEFAULT_FIELD_NAMES)
        args = [
            'sacct', '-P', '--format', 'JobId,' + self.fieldNames,
            '--jobs', ','.join(map(str, sorted(jobIdsOfInterest)))
        ]
        try:
            out = subprocess.check_output(args, universal_newlines=True)
        except OSError as e:
            raise SAcctError("Encountered OSError (%s) when running '%s'" %
                             (e, ' '.join(args)))

        self.jobs = jobs = defaultdict(dict)
        fieldNamesLower = tuple(map(str.lower, self.fieldNames.split(',')))

        for count, line in enumerate(out.split('\n')):
            if count == 0 or (count == 1 and line and line[0] == '-'):
                # First or second header line. When sacct is run with no
                # arguments it for some reason prints a second header line
                # that consists of hyphens and spaces. Check for that just
                # in case it prints it under other circumstances.
                continue
            elif line:
                fields = line.split('|')
                if fields[0].find('.') > -1:
                    # Ignore lines that have a job id like 1153494.extern
                    continue
                jobId = int(fields[0])
                if jobId in jobs:
                    raise SAcctError(
                        "Job id %d found more than once in '%s' output" %
                        (jobId, ' '.join(args)))
                if jobId in jobIdsOfInterest:
                    jobIdsOfInterest.remove(jobId)
                    fields.pop(0)
                    jobInfo = jobs[jobId]
                    for fieldName, value in zip(fieldNamesLower, fields):
                        jobInfo[fieldName] = value

        if jobIdsOfInterest:
            raise SAcctError(
                'sacct did not return information about the following job '
                'id%s: %s' % ('' if len(jobIdsOfInterest) == 1 else 's',
                              ', '.join(map(str, sorted(jobIdsOfInterest)))))

    def finished(self, jobId):
        """
        Has a job finished yet?

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: A C{bool} indicating whether the job has finished.
        """
        return self.jobs[jobId]['state'] not in {'PENDING', 'RUNNING'}
    
    def started(self, jobId):
        """
        Has a job started?
        True if job is running, complete, or failed
        False if job is pending or cancelled

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: A C{bool} indicating whether the job has started.
        """
        return self.jobs[jobId]['state'] not in {'PENDING', 'CANCELLED'}

    def cancelled(self, jobId):
        """
        Was a job cancelled?

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: A C{bool} indicating whether the job has finished.
        """
        return self.jobs[jobId]['state'][:9] == 'CANCELLED'

    def failed(self, jobId):
        """
        Did a job fail?

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: A C{bool} indicating whether the job failed.
        """
        return self.jobs[jobId]['state'] == 'FAILED'

    def completed(self, jobId):
        """
        Did a job complete?

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: A C{bool} indicating whether the job completed.
        """
        return self.jobs[jobId]['state'] == 'COMPLETED'

    def state(self, jobId):
        """
        Get a job's state.

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: The C{str} job state.
        """
        return self.jobs[jobId]['state']

    def runtime(self, jobId):
        """
        Get a job's runtime.

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: The C{str} job runtime.
        """
        return self.jobs[jobId]['elapsed']
    
    def runtime_float(self, jobId):
        """
        Get a job's runtime in hours as a decimal rather than a string

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: The C{float} job runtime in hours.
        """
        return hms_to_hours(self.runtime(jobId))
    
    def ncpus(self, jobId):
        """
        Get a job's number of cpus

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: The C{int} number of cpus.
        """
        return int(self.jobs[jobId]['ncpus'])
    
    def reqmem(self, jobId):
        """
        Get a job's requested amount of total memory

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: The C{str} job total requested memory.
        """
        return self.jobs[jobId]['reqmem']
    
    def reqmem_float(self, jobId):
        """
        Get a job's requested amount of total memory
        with K interpreted as 1E3,
        M as 1E6, etc

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: The C{float} requested memory.
        """
        return parse_mem_str(self.reqmem(jobId))
    
    def ncpus_eff(self, jobId):
        """
        If requested memory is > 4000M per cpu
        give the effective number of cpus requested
        assuming each has 4000M

        @param jobId: An C{int} job id.
        @raise KeyError: If the job id cannot be found.
        @return: The C{int} effective number of cpus.
        """
        mem_per_cpu = self.reqmem_float(jobId) / self.ncpus(jobId)
        if mem_per_cpu > 4000E6:
            return int(ceil(self.reqmem_float(jobId)/4000E6))
        else:
            return self.ncpus(jobId)


    def summarize(self, jobId):
        """
        Summarize a job's state.

        @param jobId: An C{int} job id.
        @raise KeyError: If the job has not yet terminated.
        @return: a C{str} describing the job's state.
        """
        jobInfo = self.jobs[jobId]
        return ', '.join(
            '%s=%s' % (fieldName, jobInfo[fieldName.lower()])
            for fieldName in self.fieldNames.split(','))



test_jj = 0
def submit(cmd, test=False):
    """Where cmd includes sbatch"""
    global test_jj, submitted_jobs
    logging.info(cmd)
    if test:
        job_id = test_jj
        test_jj += 1
    else:
        res = subprocess.check_output(cmd, shell=True).strip()
        logging.info(res)
        if not res.startswith(b"Submitted batch"):
            raise RuntimeError(f"Submission failed for: {cmd}")
        job_id = int(res.split()[-1])
        if job_id not in submitted_jobs.keys():
            submitted_jobs[job_id] = {}
        submitted_jobs[job_id]["cmd"] = cmd
    return job_id

def submit_aftersomething(cmd, dependencies=[], test=False, sacct=None, mode="afterok", singleton=False):
    if isinstance(dependencies, int):
        dependencies = [dependencies]

    if isinstance(dependencies, list):
        if sacct is None:
            deps = [f"{dep}" for dep in dependencies]
        else:
            deps = [f"{dep}" for dep in dependencies if ((dep in sacct.jobs.keys() and not sacct.completed(dep)) or dep not in sacct.jobs.keys())]

    if mode not in ["afterok", "afternotok", "afterany"] and deps:
        raise RuntimeWarning(f"{mode} isn't coded up yet, might not work")

    separator = ":"
    if mode == "afternotok":
        separator = "?afternotok:"

    if not deps:
        if singleton:
            _cmd = f"sbatch --dependency=singleton {cmd}"
        else:
            _cmd = f"sbatch {cmd}"
    else:
        dep_str = separator.join(deps)
        if singleton:
            if "?" in separator:
                raise RuntimeError(f"singleton is incompatible with ? dependency {mode}")
            dep_str += ",singleton"
        _cmd = f'sbatch --dependency={mode}:{dep_str} {cmd}'

    job_id = submit(_cmd, test=test)
    return job_id


def submit_afterok(cmd, dependencies=[], test=False, sacct=None, singleton=False):
    """Where cmd does not include sbatch
    tests dependencies against sacct, otherwise if already completed sbatch seems to throw an error"""
    job_id = submit_aftersomething(cmd, dependencies=dependencies, test=test, sacct=sacct, mode="afterok", singleton=singleton)
    return job_id


def submit_afternotok(cmd, dependencies=[], test=False, sacct=None, singleton=False):
    """
    (for job auto-resubmission)
    submit job with dependancy that it will run if any of the dependencies exit in a failed state
    """
    if singleton:
        print("WARNING: singleton is not compatible with submit_afternotok; ignoring it")
    job_id = submit_aftersomething(cmd, dependencies=dependencies, test=test, sacct=sacct, mode="afternotok", singleton=False)
    return job_id

def submit_afterany(cmd, dependencies=[], test=False, sacct=None, singleton=False):
    """
    submit job with dependancy that it will run if all of the dependencies finish
    """
    job_id = submit_aftersomething(cmd, dependencies=dependencies, test=test, sacct=sacct, mode="afterany", singleton=singleton)
    return job_id


def check_job_int(stage, jobs_dict, sacct):
    """
    Use where stage in jobs_dict corresponds to just one job number
    stage = string like 'ffa'
    """
    global submitted_jobs
    stg = jobs_dict.get(stage, None)

    if stg is not None:
        outstr = f"{stage.upper()}: {stg}: {sacct.state(stg)}"
        submitted_jobs[stg]["status"] = sacct.state(stg)
        if sacct.completed(stg):
            outstr += f" {sacct.runtime(stg)}"
        logging.info(outstr)
    else:
        logging.info(f"{stage.upper()} JOB NOT FOUND")


def check_job_list(stage, jobs_dict, sacct):
    """
    Use where stage in jobs_dict corresponds to a list of job numbers
    stage = string like 'ffa'
    """
    global submitted_jobs
    stg = jobs_dict.get(stage, None)

    if stg is not None:
        for j in stg:
            outstr = f"{stage.upper()}: {j}: {sacct.state(j)}"
            submitted_jobs[j]["status"] = sacct.state(j)
            if sacct.completed(j):
                outstr += f" {sacct.runtime(j)}"
            logging.info(outstr)
    else:
        logging.info(f"{stage.upper()} JOB NOT FOUND")

def check_job_dict(stage, jobs_dict, sacct, cdm_strings, needallcmds=True):
    """
    Use where stage in jobs_dict is a dict of jobs with str(cdm) as keys
    and each cdm cooresponds to one job only
    stage = string like 'ffa'
    """
    global submitted_jobs
    stg = jobs_dict.get(stage, None)

    if stg is not None:
        for cdm in cdm_strings:
            j = stg.get(cdm, None)
            if j is None:
                if needallcmds:
                    logging.info(f"{stage.upper()}: {cdm}: PROBLEM: no job found")
            else:
                outstr = f"{stage.upper()}: {cdm}: {j}: {sacct.state(j)}"
                submitted_jobs[j]["status"] = sacct.state(j)
                if sacct.completed(j):
                    outstr += f" {sacct.runtime(j)}"
                logging.info(outstr)
    else:
        logging.info(f"{stage.upper()} JOB NOT FOUND")

def check_job_dict_list(stage, jobs_dict, sacct, cdm_strings, list_lengths={}):
    """
    Use where stage in jobs_dict is a dict of jobs with str(cdm) as keys
    and each cdm cooresponds to a list of jobs
    stage = string like 'ffa'
    list_length is a dict with the expected number of jobs per cdm string
    {cdm_str: list_length}
    If not passed in, list length is assumed to be 1 (but it must still be a list)
    """
    global submitted_jobs
    stg = jobs_dict.get(stage, None)

    if stg is not None:
        for cdm in cdm_strings:
            jj = stg.get(cdm, None)
            if (len(jj) != list_lengths.get(cdm, 1)):
                logging.info(f"{stage.upper()}: {cdm}: PROBLEM: expected {list_lengths.get(cdm, 1)} jobs and found {len(jj)}")
            for j in jj:
                outstr = f"{stage.upper()}: {cdm}: {j}: {sacct.state(j)}"
                submitted_jobs[j]["status"] = sacct.state(j)
                if sacct.completed(j):
                    outstr += f" {sacct.runtime(j)}"
                logging.info(outstr)
    else:
        logging.info("{stage.upper()} JOBS NOT FOUND")

def get_ignoreplans_from_log(slurm_log):
    with open(slurm_log, "r") as f:
        slurmlines = f.readlines()
    ignplns = []
    for ln in slurmlines:
        if ln[:9] == "DONE PLAN":
            pln = json.loads(ln[10:].strip())
            ignplns.append(pln)
    return ignplns

def get_ignoredars_from_log(slurm_log):
    with open(slurm_log, "r") as f:
        slurmlines = f.readlines()
    ignoredrs = []
    for ln in slurmlines:
        if ln[:11] == "DONE UNPACK":
            dar = ln[12:].strip()
            ignoredrs.append(dar)
    return ignoredrs

def get_ignoreprepfolds_from_log(slurm_log):
    with open(slurm_log, "r") as f:
        slurmlines = f.readlines()
    prepfold_status = {}
    for ln in slurmlines:
        if ln[:8] == "prepfold":
            cmd = ln.strip()
            prepfold_status[cmd] = "STARTED"
        if ln[:5] == "Done.":
            prepfold_status[cmd] = "DONE"
    ignoreprepfolds = [cmd for cmd in prepfold_status.keys() if prepfold_status[cmd]=="DONE"]
    return ignoreprepfolds

def get_prepfold_commands_from_sbatch(sbatch_name):
    with open(sbatch_name, "r") as f:
        cmds = []
        for ln in f.readlines():
            if ln[:7] == "prepfold":
                cmds.append(ln.strip())
    return cmds

def update_prepfold_sbatch(prepfold_sbatch_name, ignoreprepfolds):
    with open(prepfold_sbatch_name, "r") as f:
        alllines = f.readlines()
    for i, ln in enumerate(copy.deepcopy(alllines)):
        tmpln = ln.strip()
        cmd = tmpln[:tmpln.rfind("  &&")]
        if cmd in ignoreprepfolds:
            alllines[i-1] = "#" + alllines[i-1]
            alllines[i] = "#" + alllines[i]
            if alllines[i+1][:15] == "echo `date`  &&":
                alllines[i+1] = "#" + alllines[i+1]

    with open(prepfold_sbatch_name, "w") as f:
        for ln in alllines:
            f.write(ln)


def get_ignorepulsarxfolds_from_log(slurm_log):
    with open(slurm_log, "r") as f:
        slurmlines = f.readlines()
    pulsarxfold_status = {}
    for ln in slurmlines:
        if ln[:14] == "apptainer exec":
            cmd = ln.strip()
            pulsarxfold_status[cmd] = "STARTED"
        if ln[:8] == "Done cdm":
            pulsarxfold_status[cmd] = "DONE"
    ignorepulsarxfolds = [cmd for cmd in pulsarxfold_status.keys() if pulsarxfold_status[cmd]=="DONE"]
    return ignorepulsarxfolds

def update_pulsarxfold_sbatch(pulsarx_fold_sbatch_name, ignorepulsarxfolds):
    with open(pulsarx_fold_sbatch_name, "r") as f:
        alllines = f.readlines()
    for i, ln in enumerate(copy.deepcopy(alllines)):
        tmpln = ln.strip()
        cmd = tmpln[:tmpln.rfind("  &&")]
        if cmd in ignorepulsarxfolds:
            for j in [i-4, i-3, i-2, i-1, i, i+1, i+2, i+3]:
                alllines[j] = "#" + alllines[j]

    with open(pulsarx_fold_sbatch_name, "w") as f:
        for ln in alllines:
            f.write(ln)


def update_submitted_jobs_dict(jid, stage, script, cdm=None, test=False):
    global submitted_jobs
    if not test:
        submitted_jobs[jid]["stage"] = stage
        submitted_jobs[jid]["script"] = script
        if cdm is not None:
            submitted_jobs[jid]["cdm"] = cdm

def find_failure_points(sacct, jobs, first_only=False):
    """
    Input:
    jobs (dict) = in the jobs dict (<=> jobs.yaml)
    sacct (SAcct) = a SAcct object (which must contain all jobs in the jobs dict)
    first_only (bool) = if True the output dict will only contain the first failure point encountered
                        (NB this is not wholly ideal as ffa and fft-downstream precesses aren't dependent on each other)

    Output:
    if sacct is None, or jobs does not contain "preprocess" (aka the pipeline has not been run before):
    returns None

    if no failures found: (doesn't mean everything completed, things could still be running):
    returns {}

    if the failure occured within the fft farm run:
    returns "fft_farm"

    if failures occurred elsewhere:
    returns a dict of the form {job_number: label}
    where label is a string identifying where in the pipeline the failure happened
    e.g.
        dedisp_34.560_0
        sifting
        bin2datinf_311.040
    """
    if sacct is None:
        return None
    if jobs.get("preprocess", {}) == {}:
        return None
    jobs_labels = {}

    preprocess_jobs = []
    if jobs.get("preprocess", {}):
        preprocess_jobs = [j for j in jobs.get("preprocess", {}).values()]
        jobs_labels = {j:f"preprocess_{k}" for k,j in jobs.get("preprocess", {}).items()}

    dedisp_jobs = []
    if jobs.get("dedisp", {}):
        for k, loj in jobs['dedisp'].items():
            for i, j in enumerate(loj):
                dedisp_jobs.append(j)
                jobs_labels[j] = f"dedisp_{k}_{i}"

    bin2datinf_jobs = []
    if jobs.get("bin2datinf", {}):
        bin2datinf_jobs = [j for j in jobs["bin2datinf"].values()]
        for k,j in jobs.get("bin2datinf", {}).items():
            jobs_labels[j] = f"bin2datinf_{k}"

    submit_fft_jobs = []
    if jobs.get("fft", 0):
        submit_fft_jobs = [jobs.get("fft")]

    check_past_fft = False
    if submit_fft_jobs:
        jobs_labels[submit_fft_jobs[0]] = "submit_fft"
        if sacct.completed(submit_fft_jobs[0]):
            if os.path.exists("fft_farm"):
                fft_farm_status, fft_farm_query = get_metafarm_state("fft_farm")
                if fft_farm_status == "COMPLETE":
                    check_past_fft = True
                elif fft_farm_status == "FAILED":
                    logging.info(f"Problem with fft farm:\n{fft_farm_query}")
                    return "fft_farm"
            else:
                logging.info("fft farm submitted successfully but no fft_farm directory exists")
                return "fft_farm"

    post_fft_jobs = []
    if check_past_fft:
        j = jobs.get("sifting", 0)
        if j:
            post_fft_jobs.append(j)
            jobs_labels[j] = "sifting"

        j = jobs.get("ffa_unpack",0)
        if j:
            post_fft_jobs.append(j)
            jobs_labels[j] = "ffa_unpack"

        j = jobs.get("ffa",0)
        if j:
            post_fft_jobs.append(j)
            jobs_labels[j] = "ffa"

        loj = jobs.get("folding", [])
        if loj:
            if isinstance(loj, dict):  # new scheme, dict indexed by cdm
                post_fft_jobs.extend([j for j in jobs.get("folding", {}).values()])
                jobs_labels = {j:f"folding_{k}" for k,j in jobs.get("folding", {}).items()}
            else:
                for i, j in enumerate(loj):  # old scheme, list of jobs
                    post_fft_jobs.append(j)
                    jobs_labels[j] = f"folding_{i}"

        loj = jobs.get("folding_pulsarx", [])
        if loj:
            if isinstance(loj, int):  # new scheme, int
                post_fft_jobs.append(j)
                jobs_labels[j] = "folding_pulsarx"
            else:
                for i, j in enumerate(loj):  # old scheme, list of jobs
                    post_fft_jobs.append(j)
                    jobs_labels[j] = f"folding_pulsarx_{i}"

        loj = jobs.get("ffa_folding", {})
        if loj:
            post_fft_jobs.extend([j for j in loj.values()])
            jobs_labels = {j:f"ffa_folding_{k}" for k,j in jobs.get("ffa_folding", {}).items()}

        j = jobs.get("ffa_folding_pulsarx", False)
        if j:
            post_fft_jobs.append(j)
            jobs_labels[j] = "ffa_folding_pulsarx"



    failures = {}
    for j in [*preprocess_jobs, *dedisp_jobs, *bin2datinf_jobs, *submit_fft_jobs, *post_fft_jobs]:
        # don't care about anything that's still running, things that were successful, or things that were cancelled
        if sacct.finished(j) and not sacct.completed(j) and not sacct.cancelled(j):
            failures[j] = jobs_labels[j]
            if first_only:
                break

    return failures

def get_metafarm_state(farm_dir="fft_farm"):
    if os.path.exists(os.path.join(farm_dir, "DONE")):
        query = None
        status = "COMPLETE"
    else:
        query = subprocess.getoutput("module load meta-farm; cd fft_farm; query.run")
        status = parse_metafarm_output(query)
    return status, query

def parse_metafarm_output(query_string):
    if isinstance(query_string, bytes):
        query_string = query_string.decode('UTF-8')

    out_state = None
    if query_string[:30] == "The whole serial farm is DONE!":
        out_state = "COMPLETE"
    elif "running jobs" in query_string:
        out_state = "RUNNING"
    elif query_string[:19] == "Current run is done":
        out_state = "FAILED"

    if out_state is None:
        raise RuntimeError(f"Could not parse meta-farm query string: {query_string}")
    return out_state

def init_jobs(jobs, ky):
    """Initialise jobs[ky] = {}
    """
    if ky not in jobs.keys():
        jobs[ky] = {}

def read_jobs(jobsyaml_fname="jobs.yaml"):
    all_prev_jobs_ = []
    prev_stages_ = []
    jobs_ = {}
    if os.path.exists(jobsyaml_fname):
        with open(jobsyaml_fname, "r") as f:
            tmp_jobs_ = yaml.safe_load(f)
        prev_stages_ = copy.deepcopy(list(tmp_jobs_.keys()))
        for ky in list(tmp_jobs_.keys()):
            if not tmp_jobs_[ky]:
                continue
            jobs_[ky] = tmp_jobs_[ky]
            if isinstance(jobs_[ky], int):
                all_prev_jobs_.append(jobs_[ky])
            elif isinstance(jobs_[ky], list):
                all_prev_jobs_.extend(jobs_[ky])
            elif isinstance(jobs_[ky], dict):
                for kyy in jobs_[ky].keys():
                    x = jobs_[ky][kyy]
                    if isinstance(x, list):
                        all_prev_jobs_.extend(x)
                    else:
                        all_prev_jobs_.append(x)
            else:
                raise TypeError(f"jobs_[{ky}] is a {type(jobs_[ky])} and haven't coded how to parse this")
    else:
        logging.info(f"{jobsyaml_fname} not found")
    all_prev_jobs_ = [x for x in all_prev_jobs_ if x]

    if all_prev_jobs_:
        all_prev_jobs_ = list(np.unique(all_prev_jobs_))

    return jobs_, all_prev_jobs_, prev_stages_

def read_submitted_jobs_sacct(submittedjobsyaml_fname="submitted_jobs.yaml", all_prev_jobs=[]):
    if os.path.exists(submittedjobsyaml_fname):
        with open(submittedjobsyaml_fname, "r") as fin:
            submitted_jobs_ = yaml.safe_load(fin)
    # shouldn't apply except for when had already run pipeline prior to submitted_jobs.yaml being a thing
    else:
        submitted_jobs_ = {}
        for prev_job in all_prev_jobs:
            submitted_jobs_[int(prev_job)] = {}

    if set(submitted_jobs_).intersection(set(all_prev_jobs)) != set(all_prev_jobs):
        left_out_jobs = sorted(list(set(all_prev_jobs) - set(submitted_jobs_)))
        for loj in left_out_jobs:
            submitted_jobs_[int(loj)] = {}
        logging.warning(f"Some prev jobs are not in submitted jobs: {left_out_jobs}")

    sacct_ = None
    if all_prev_jobs:
        # NB this would wipe out all_prev_jobs without the copy
        sacct_ = SAcct(copy.deepcopy(all_prev_jobs))

    return submitted_jobs_, sacct_


# assume ran setup already and have both files and a config file
if __name__ == "__main__":
    all_stages = ["preprocess", "dedisp", "bin2datinf", "fft", "ffa", "ffa_unpack", "sifting", "folding", "folding_pulsarx", "ffa_folding", "ffa_folding_pulsarx", "finish1", "finish2"]

    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Start pipeline. Run in dirctory containing the fil files",
    )

    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
    )

    parser.add_argument(
        "-s",
        "--stages",
        help="Which stages of the pipeline to run",
        nargs='+',
        default=all_stages,
    )

    parser.add_argument(
        "-r",
        "--resume",
        help="Resume from where got to (according to jobs.yaml)",
        action='store_true',
    )

    parser.add_argument(
        "-t",
        "--test",
        help="Run in test mode. Only print the sbatch commands but don't submit them (NB this will still remake the bash scripts)",
        action='store_true',
    )

    parser.add_argument(
        "--status",
        help="check status of jubs in jobs.yaml, don't run anything",
        action='store_true',
    )

    parser.add_argument(
        "-o",
        '--overwrite',
        help="Overwrite batch scripts if they already exists",
        action='store_true',
    )

    parser.add_argument(
        "-a",
        "--auto",
        action="store_true",
        help="Auto-resubmit the pipeline upon a non-fft-farm failure"
    )

    parser.add_argument(
        "-v",
        "--verbose",
        help="Increase logging level to debug",
        action="store_const",
        dest="loglevel",
        const=logging.DEBUG,
        default=logging.INFO,
    )

# args = parser.parse_args(args_in)
    args = parser.parse_args()

    # Troubleshoot-ability
    # also write pipeline output to file
    if not args.status or args.test:
        # write log to file as well
        datestr = f"{datetime.now():%Y-%m-%d}"
        logFile = f"pipeline_run_{datestr}"
        handlers = [logging.FileHandler(logFile), logging.StreamHandler(sys.stdout)]
    else:
        handlers = [logging.StreamHandler(sys.stdout)]

    logging.basicConfig(
        format="%(asctime)s %(levelname)s:%(message)s",
        datefmt="%d-%b-%y %H:%M:%S",
        level=args.loglevel,
        handlers=handlers
    )

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)


    # Reproducability:
    # log the githash of chime_psr_survey_pipeline and pulsar_code_bits_and_pieces
    # and record the config used
    if not args.status or args.test:
        cwd = os.path.abspath(os.curdir)
        dirs_to_grab_hash = [
            config["bits_and_pieces_dir"],
            config["pipeline_dir"]
        ]
        with open(f"config_{logFile}.yaml", "w") as ftmp:
            yaml.dump(config, ftmp)

        for dtgh in dirs_to_grab_hash:
            os.chdir(dtgh)
            githash = subprocess.getoutput("git rev-parse HEAD")
            logging.info(f"Githash of {dtgh}: {githash}")

        os.chdir(cwd)


    if args.overwrite:
        logging.info("Have chosen to overwrite pre-existing .batch scripts")


    if set(args.stages).difference(set([*all_stages, "all"])):
        raise RuntimeError(f"Non-existent stages passed in: {args.stages}")

    if args.stages == ["all"]:
        args.stages = all_stages
    # to do the stages thing, should really have some way of checking the state of the directory and that all of the required things exist

    all_prev_jobs = []
    prev_stages = []
    jobs = {}

    if os.path.exists("jobs.yaml") and not args.resume and not args.status:
        logging.warning("Running pipeline WITHOUT resume but jobs.yaml exists!")
        logging.warning("Ctrl+c if this was a mistake\nPausing for 10 seconds before continuing")
        sleep(10)

    if args.resume or args.status:
        jobs, all_prev_jobs, prev_stages = read_jobs()

    # if farm hasn't completed (and it's not just a status query) remove all post_fft stages
    farm_complete = False
    if os.path.exists("fft_farm/DONE"):
        farm_complete = True

    if not (farm_complete or args.status):
        for post_fft_stg in ["ffa", "ffa_unpack", "sifting", "folding", "folding_pulsarx", "ffa_folding", "ffa_folding_pulsarx", "finish1", "finish2"]:
            if post_fft_stg in args.stages:
                args.stages.remove(post_fft_stg)
            _tmp = jobs.pop(post_fft_stg, None)

    logging.info(f"Initial jobs dict:\n{jobs}")
    logging.info(f"all_prev_jobs:\n{all_prev_jobs}")

    if args.status and not all_prev_jobs:
        logging.info("NO jobs")
        sys.exit(1)

    # submitted_jobs stores all jobs submitted (e.g. if jobs failed and reran pipeline.py, this would still contain the original jobs too)
    # form is
    # job_id: dict with keys "cmd", "script", "stage", "cdm" "state"
    submitted_jobs, sacct = read_submitted_jobs_sacct(all_prev_jobs=all_prev_jobs)

    if not args.status:
        logging.info(f"Will run stages: {args.stages}")

    dedisp_method = DedispersionMethod(config.get("dedisp_method", "fdmt"))
    logging.info(f"Dedispersion method: {dedisp_method.method}")

    filfiles = sorted(glob.glob("*pow.fil"))
    logging.info(f"filfiles:\n{filfiles}")

    # get cdm strings from fil files (with appropriate precision so can just put them straight into fdmt_<cdm> dir names)
    dmprec = config["dedisp_plan"].get("dmprec", 2)
    cdm_strs = [f"{get_coherent_DM_from_fil_name(filfile, config):.{dmprec}f}" for filfile in filfiles]
    cdm_strs_config = [f"{cdm:.{dmprec}f}" for cdm in config['coherent_dms']]
    if set(cdm_strs_config) != set(cdm_strs):
        logging.error(f"coherent dms from config ({sorted(cdm_strs_config)}) do not match those from fil files ({sorted(cdm_strs)}, {filfiles})")
        sys.exit(2)
    logging.info(f"cdm_strs:\n{cdm_strs}")

    if args.status:
        logging.info("STATUS:")
        check_job_dict('preprocess', jobs, sacct, cdm_strs_config)

        expected_lengths = {}
        if dedisp_method.fdmt or dedisp_method.pyfdmt:
            # there is a better way to do this, I'm just v tired right now
            for cdm_str in cdm_strs_config:
                for cdm in config["coherent_dms"]:
                    if f"{cdm:.{dmprec}f}" == cdm_str:
                        break
                expected_lengths[cdm_str] = len(config['dedisp_plan'][cdm])
        check_job_dict_list('dedisp', jobs, sacct, cdm_strs_config, expected_lengths)

        if dedisp_method.fdmt or dedisp_method.pyfdmt:
            check_job_dict('bin2datinf', jobs, sacct, cdm_strs_config)

        check_job_int('auto_resubmit', jobs, sacct)

        check_job_int('fft', jobs, sacct)

        if os.path.exists("fft_farm"):
            logging.info("FFT_FARM: EXISTS")
            fft_farm_status, fft_farm_query = get_metafarm_state("fft_farm")
            logging.info(f"FFT_FARM: {fft_farm_status}")
        else:
            logging.info("FFT_FARM: NOT FOUND")

        check_job_int('sifting', jobs, sacct)

        if 'folding' in jobs:
            # account for old folding jobs format
            if isinstance(jobs['folding'], list):
                check_job_list('folding', jobs, sacct)
            # new format
            elif isinstance(jobs['folding'], dict):
                check_job_dict('folding', jobs, sacct, cdm_strs_config, needallcmds=False)

        if 'folding_pulsarx' in jobs:
            # account for old folding jobs format
            if isinstance(jobs['folding_pulsarx'], list):
                check_job_list('folding_pulsarx', jobs, sacct)
            # new format
            elif isinstance(jobs['folding_pulsarx'], int):
                check_job_int('folding_pulsarx', jobs, sacct)

        check_job_list('folding_pulsarx_ffa', jobs, sacct)  # this should be removable soon

        if (dedisp_method.fdmt or dedisp_method.pyfdmt):
            check_job_int('ffa_unpack', jobs, sacct)
        check_job_int('ffa', jobs, sacct)

        check_job_int('finish1', jobs, sacct)

        check_job_dict('ffa_folding', jobs, sacct, cdm_strs_config, needallcmds=False)
        check_job_int('ffa_folding_pulsarx', jobs, sacct)

        check_job_int('finish2', jobs, sacct)

        logging.info("Updating submitted_jobs.yaml")
        with open("submitted_jobs.yaml", "w") as f:
            yaml.dump(submitted_jobs, f)

        sys.exit(0)


    # Check failure points (if they exist) and decide whether to run the rest of the pipeline
    if args.auto:
        failures = find_failure_points(sacct, jobs, first_only=True)
        if failures is None:
            # never ran pipeline before
            # run pipeline
            # submit auto-resubmit job
            pass
        elif failures == "fft_farm":
            if submitted_jobs:
                logging.info("Updating submitted_jobs.yaml")
                with open("submitted_jobs.yaml", "w") as f:
                    yaml.dump(submitted_jobs, f)
            logging.info("Failure in fft farm; exiting with non-zero status")
            sys.exit(1)
            # update submitted_jobs etc but make the exit status non-zero
            # I want the sbatch job to flag this as a failure and email me
        elif failures == {}:
            # everything is running fine
            # OR everything has yet to run
            # NB auto-resubmit runs the pipeline so this has to continue if the prev_jid
            # is running!
            # submit the auto-resubmit job if it doesn't already exist
            prev_jid = jobs.get("auto_resubmit", None)
            if prev_jid is not None:
                submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
                if not sacct.started(prev_jid):
                    logging.info(f"Previous auto_resubmit job found {prev_jid} is {sacct.state(prev_jid)}")
                    logging.info("Will not auto resubmit")
                    args.auto = False

        elif failures:
            failure_jid_last = list(failures.keys())[0]
            failure_label_last = failures[failure_jid_last]
            logging.info(f"Pipeline failed at: {failure_label_last} ({failure_jid_last})")

            if (failure_label_last == "sifting") or ("fold" in failure_label_last) or ("ffa" in failure_label_last):
                # At the moment, should never hit this anyway
                # the resubmit is done with dependencies to watch for pre-fft failures, not post-fft ones
                # would have to launch it again after submitting the ffa/ffa_unpack/folding/folding_pulsarx/ffa_fold jobs
                logging.info("Resuming sifting/folding/ffa is not implemented yet")
                if submitted_jobs:
                    logging.info("Updating submitted_jobs.yaml")
                    with open("submitted_jobs.yaml", "w") as f:
                        yaml.dump(submitted_jobs, f)
                logging.info(f"Failure in {failure_label_last}; exiting with non-zero status")
                sys.exit(1)

            with open("failures.csv", "a") as fout:
                fout.write(f"{failure_label_last},{failure_jid_last}\n")

            with open("failures.csv", "r") as fin:
                tmp_lines = fin.readlines()
            failure_labels = []
            failure_jids = []
            for ln in tmp_lines:
                strp = ln.strip()
                flbl, fj = strp.split(",")
                failure_labels.append(flbl)
                failure_jids.append(fj)
            logging.info(f"All failures (including this one):\n{failure_labels}")

            if failure_labels.count(failure_label_last) > 1:
                logging.info(f"Already failed at {failure_label_last}")
                logging.info("Not running pipeline again, exiting with non-zero status")
                if submitted_jobs:
                    logging.info("Updating submitted_jobs.yaml")
                    with open("submitted_jobs.yaml", "w") as f:
                        yaml.dump(submitted_jobs, f)
                sys.exit(1)


    # write preprocess scripts (downsampling, fdp, extra stats)

    # set running and grap job numbers
    if "preprocess" in args.stages:
        init_jobs(jobs, "preprocess")
        for i, cdm in enumerate(cdm_strs):
            prev_jid = jobs["preprocess"].get(cdm, [])
            if prev_jid:
                logging.info(f"previous job found: preprocess for cdm {cdm}: {prev_jid} {sacct.state(prev_jid)}")
                submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)

                if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                    logging.info(f"Skipping")
                    continue

            # droptot_downsamp_rfifind_onefile_bash_maker
            preprocess_script = write_preprocess_sbatch(filfiles[i], config, overwrite=args.overwrite)
            # set running
            jobs["preprocess"][cdm] = submit_afterok(preprocess_script, test=args.test)
            update_submitted_jobs_dict(jobs["preprocess"][cdm], "preprocess", preprocess_script, cdm=cdm, test=args.test)

    #  get _fdp.fil names
    filfiles_fdp = [f'{filfile[:filfile.rfind(".fil")]}_fdp.fil' for filfile in filfiles]


    # dedispersion
    if 'dedisp' in args.stages:
        init_jobs(jobs, "dedisp")

        for i, cdm in enumerate(cdm_strs):
            fdmt_script_names = get_dedisp_sbatch_names(filfiles_fdp[i], config)
            prev_jids = jobs["dedisp"].get(cdm, [None]*len(fdmt_script_names))
            ignoreplans = []

            # loop through, looking for partially-completed scripts
            for j, fdmt_script_name in enumerate(fdmt_script_names):
                prev_jid = prev_jids[j]
                if prev_jid is not None:
                    submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
                    # if the script ran fine then move on
                    if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                        continue

                    if (dedisp_method.fdmt or dedisp_method.pyfdmt):
                        # look at slurm .out files to see which plans completed
                        slurm_logs = glob.glob(f"slurm*{prev_jid}.out")
                        if sacct.cancelled(prev_jid):
                            ignoreplans_this_script = []
                        else:
                            if len(slurm_logs) != 1:
                                raise RuntimeError(f"Something weird happened, glob for slurm*{prev_jid}.out returned {slurm_logs}")
                            ignoreplans_this_script = get_ignoreplans_from_log(slurm_logs[0])

                        # if some plans completed then move the existing script so it's preserved, add plans to ignoreplans
                        if ignoreplans_this_script:
                            ignstring = "\n".join([f"{ignpln}" for ignpln in ignoreplans_this_script])

                            logging.info(f"Some plans within {fdmt_script_name} ran successfully:\n{ignstring}")
                            x = 0
                            move_fdmt_script_to = f"{fdmt_script_name[:fdmt_script_name.rfind('.batch')]}_prev_{x}.batch"
                            while os.path.exists(move_fdmt_script_to):
                                x += 1
                                move_fdmt_script_to = f"{fdmt_script_name[:fdmt_script_name.rfind('.batch')]}_prev_{x}.batch"
                            logging.info(f"Moving {fdmt_script_name} to {move_fdmt_script_to} so a new one can be written")
                            os.rename(fdmt_script_name, move_fdmt_script_to)
                            if args.test:
                                logging.info(f"To move this back after the test do:\nmv {move_fdmt_script_to} {fdmt_script_name}")
                            else:
                                logging.info(f"changing script field in submitted jobs to {move_fdmt_script_to}")
                                submitted_jobs[prev_jid]["script"] = move_fdmt_script_to
                            ignoreplans.extend(ignoreplans_this_script)

            # write new scripts if necessary and set jobs running
            fdmt_scripts = write_dedisp_sbatch(filfiles_fdp[i], config, overwrite=args.overwrite, ignoreplans=ignoreplans)
            jids = copy.deepcopy(prev_jids)

            for j, fdmt_script in enumerate(fdmt_scripts):
                prev_jid = prev_jids[j]
                if prev_jid is not None:
                    logging.info(f"previous job found: dedisp for cdm {cdm} {j}: {prev_jid} {sacct.state(prev_jid)}")
                    if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                        logging.info(f"Skipping")
                        continue

                deps = []
                if "preprocess" in args.stages:
                    deps.append(jobs["preprocess"][cdm])

                singleton = False
                if dedisp_method.pulsarx:
                    # only let one pulsarx job run at a time
                    singleton=True

                jids[j] = submit_aftersomething(fdmt_script, dependencies=deps, test=args.test, sacct=sacct, mode="afterok", singleton=singleton)
                update_submitted_jobs_dict(jids[j], "dedisp", fdmt_script, cdm=cdm, test=args.test)

            jobs["dedisp"][cdm] = jids

    # make bin2datinf.batch
    if ("bin2datinf" in args.stages) and (dedisp_method.fdmt or dedisp_method.pyfdmt):
        if not os.path.exists("bin2datinf.batch") or args.overwrite:
            with open("bin2datinf.batch", "w") as fout:
                fout.write(make_bin2datinf_bash_string(config))

    #    set bin2datinf.batch <fdmt_dir_name> running, dependent on the appropriate fdmt jobs, get job numbers
        init_jobs(jobs, "bin2datinf")
        for i, cdm in enumerate(cdm_strs):
            prev_jid = jobs["bin2datinf"].get(cdm, [])
            if prev_jid:
                logging.info(f"previous job found: bin2datinf for cdm {cdm}: {prev_jid} {sacct.state(prev_jid)}")
                submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
                if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                    logging.info(f"Skipping")
                    continue

            fdmt_dir = f"fdmt_{cdm}"
            jobs["bin2datinf"][cdm] = submit_afterok(f"bin2datinf.batch {fdmt_dir}", dependencies=jobs["dedisp"][cdm], test=args.test, sacct=sacct)
            update_submitted_jobs_dict(jobs["bin2datinf"][cdm], "bin2datinf", "bin2datinf.batch", cdm=cdm, test=args.test)


    # setup fft farm, dependent on ALL of the bin2datinf jobs
    if "fft" in args.stages:
        if os.path.exists("fft_farm"):
            logging.warning("fft_farm already exists, use meta commands within that dir to query its status (query.run) or to continue a stalled run (submit.run <njobs>)")
            logging.warning(f'If you wish to overwrite it, run:\npython {os.path.join(config["pipeline_dir"], "setup_fft_farm.py")} -o\n and set the farm off manually with submit.run')
            sys.exit(1)

        prev_jid = jobs.get("fft", None)
        run_fft = True
        if prev_jid is not None:
            logging.info(f"previous job found: fft: {prev_jid} {sacct.state(prev_jid)}")
            submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
            if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                logging.info(f"Skipping")
                run_fft = False
        if run_fft:
            if (dedisp_method.fdmt or dedisp_method.pyfdmt):
                fft_deps = [jobs["bin2datinf"][cdm] for cdm in cdm_strs]
            else:
                fft_deps = []
                for ky, dedisp_joblist in jobs['dedisp'].items():
                    fft_deps.extend(dedisp_joblist)
            # if submit_farm.batch doesn't exist, copy it over
            submit_fft_script_name = write_submit_fft_sbatch(config, args.configfn)

            jobs["fft"] = submit_afterok(submit_fft_script_name, dependencies=fft_deps, test=args.test, sacct=sacct)
            update_submitted_jobs_dict(jobs["fft"], "fft", submit_fft_script_name, test=args.test)

    # ffa auto-runs as part of fft, but if something went wrong want to resubmit
    # BUT check first to see if setup was completed
    if (("ffa_unpack" in args.stages and "ffa_unpack" in jobs.keys()) or ("ffa" in args.stages and "ffa" in jobs.keys())) and args.resume:
        if not os.path.exists("ffa"):
            logging.warning("ffa diretory does not exist, this should not happen. Skipping ffa_unpack and ffa")
            _tmp = jobs.pop('ffa_unpack', None)
            _tmp = jobs.pop('ffa', None)
            if 'ffa_unpack' in args.stages:
                args.stages.remove['ffa_unpack']
            if 'ffa' in args.stages:
                args.stages.remove['ffa']

        elif not os.path.exists("ffa/ffa_dats.yaml"):
            logging.warning(f"ffa/ffa_dats.yaml does not exist. Run\npython {os.path.join(config['pipeline_dir'], 'ffa_setup.py')} --configfn {args.configfn} fdmt_*/*.fdmt.yaml\nand try again. Skipping ffa_unpack and ffa")
            _tmp = jobs.pop('ffa_unpack', None)
            _tmp = jobs.pop('ffa', None)
            if 'ffa_unpack' in args.stages:
                args.stages.remove['ffa_unpack']
            if 'ffa' in args.stages:
                args.stages.remove['ffa']

    # resubmit ffa_unpack if something went wrong/timed out
    # making it so you can submit it even if never been run before - e.g. if final.sh in the farm hits an error
    if "ffa_unpack" in args.stages and args.resume:
        prev_jid = jobs.get("ffa_unpack", None)
        ignoredars = []
        run_ffa_unpack = False
        if prev_jid is None:
            run_ffa_unpack = True
        else:
            logging.info(f"previous job found: ffa_unpack {prev_jid} {sacct.state(prev_jid)}")
            submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
            # if the job ran fine or is still going, move on
            if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                logging.info(f"Skipping")
                run_ffa_unpack = False
            elif not sacct.finished(jobs['fft']):
                logging.info("Job to submit fft has not completed. Shouldn't have ended up here; the fft-farm will auto-submit ffa_unpack etc")
                run_ffa_unpack = False
            elif sacct.cancelled(prev_jid):
                run_ffa_unpack = True
                ignoredars = []
            else:
                run_ffa_unpack = True
                slurm_logs = glob.glob(f"slurm*{prev_jid}.out")
                if len(slurm_logs) != 1:
                    raise RuntimeError(f"Something weird happened, glob for slurm*{prev_jid}.out returned {slurm_logs}")
                ignoredars = get_ignoredars_from_log(slurm_logs[0])

                # if run pipeline.py -r -s ffa_unpack more than once need to grab those dars too
                other_batch_files = glob.glob("ffa_dat_unpack_prev_*.batch")
                logging.info(f"Previous batch files found: {other_batch_files}, looking for slurm out files from these")
                for other_batch in other_batch_files:
                    for ky_jid, val in submitted_jobs.items():
                        if val['script'] == other_batch:
                            slurm_logs = glob.glob(f"slurm*{ky_jid}.out")
                            # don't need to check if cancelled. If was cancelled it was after script completed some dars or this batch wouldn't exist
                            if len(slurm_logs) != 1:
                                raise RuntimeError(f"Something weird happened, glob for slurm*{ky_jid}.out returned {slurm_logs}")
                            logging.info(f"Adding dars unpacked in {slurm_logs[0]} to ignoredars")
                            new_ignoredars = get_ignoredars_from_log(slurm_logs[0])
                            ignoredars.extend(new_ignoredars)

        if run_ffa_unpack:
            if ignoredars:
                ffa_unpack_script_name = "ffa_dat_unpack.batch"
                ignstring = "\n".join([f"{igndar}" for igndar in ignoredars])
                logging.info(f"Some plans within {ffa_unpack_script_name} ran successfully:\n{ignstring}")

                x = 0
                move_ffa_unpack_script_to = f"{ffa_unpack_script_name[:ffa_unpack_script_name.rfind('.batch')]}_prev_{x}.batch"
                while os.path.exists(move_ffa_unpack_script_to):
                    x += 1
                    move_ffa_unpack_script_to = f"{ffa_unpack_script_name[:ffa_unpack_script_name.rfind('.batch')]}_prev_{x}.batch"
                logging.info(f"Moving {ffa_unpack_script_name} to {move_ffa_unpack_script_to} so a new one can be written")
                os.rename(ffa_unpack_script_name, move_ffa_unpack_script_to)
                if args.test:
                    logging.info(f"To move this back after the test do:\nmv {move_ffa_unpack_script_to} {ffa_unpack_script_name}")
                else:
                    logging.info(f"changing script field in submitted jobs to {move_ffa_unpack_script_to}")
                    submitted_jobs[prev_jid]["script"] = move_ffa_unpack_script_to

            ffa_unpack_script = write_get_ffa_dat_sbatch("ffa/ffa_dats.yaml", config, "ffa", ignoredars=ignoredars)
            jid = submit_afterok(ffa_unpack_script, test=args.test, sacct=sacct)
            jobs["ffa_unpack"] = jid
            update_submitted_jobs_dict(jid, "ffa_unpack", ffa_unpack_script, test=args.test)


    if ("ffa_unpack" in jobs.keys() or dedisp_method.pulsarx) and "ffa" in args.stages and args.resume:
        run_ffa = True
        prev_jid = jobs.get('ffa', None)
        if prev_jid is not None:
            submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
            # if the script ran fine then move on
            logging.info(f"previous job found: ffa {prev_jid} {sacct.state(prev_jid)}")
            if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                logging.info(f"Skipping")
                run_ffa = False
        elif not sacct.finished(jobs['fft']):
            logging.info("Job to submit fft has not completed. Shouldn't have ended up here; the fft-farm will auto-submit ffa etc")
            run_ffa = False

        if run_ffa:
            ffa_script = "ffa.batch"
            if not os.path.exists("ffa/ffa.batch"):
                logging.info("ffa/ffa.batch does not exist, writing one")
                # get riptide config filename
                riptide_configfn = config["ffa"].get("riptide_config", "")
                if not riptide_configfn:
                    raise AttributeError(f"riptide_config neither passed in as argument nor found in {args.configfn}")

                # deal with relative filename
                if riptide_configfn[0] != "/":
                    riptide_configfn = os.path.join(os.path.dirname(args.configfn), riptide_configfn)
                    riptide_configfn = os.path.abspath(riptide_configfn)

                if not os.path.exists(riptide_configfn):
                    raise AttributeError(f"{riptide_configfn} does not exist")

                os.chdir("ffa")
                ffa_script = write_ffa_sbatch(config, riptide_configfn)
                os.chdir("..")
                

            os.chdir("ffa")
            if dedisp_method.pulsarx:
                deps = []
            else:
                deps = [jobs['ffa_unpack']]
            jid = submit_afterok(ffa_script, test=args.test, sacct=sacct, dependencies=deps)
            jobs['ffa'] = jid
            update_submitted_jobs_dict(jid, "ffa", ffa_script, test=args.test)
            os.chdir("../")

    # resubmit sifting
    # should only be resubmitting if have run fft and in a resume run
    if ("sifting" in args.stages) and ("fft" in jobs.keys()) and (args.resume):
        run_sift = True
        if not os.path.exists("fft_farm"):
            logging.warning("fft_farm does not exist. sifting requires the fft farm to be complete. Skipping")
            run_sift = False
        else: 
            prev_jid = jobs.get('sifting', None)
            if prev_jid is not None:
                submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
                # if the script ran fine then move on
                logging.info(f"previous job found: sifting {prev_jid} {sacct.state(prev_jid)}")
                if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                    logging.info(f"Skipping")
                    run_sift = False
        if run_sift:
            fft_farm_status, fft_farm_query = get_metafarm_state("fft_farm")
            if fft_farm_status != "COMPLETE":
                logging.warning("fft farm was not completed, resubmit/fix the farm and sifting will automatically run. Skipping")
            else:
                sift_script = write_sifting_sbatch(config, args.configfn)
                jid = submit_afterok(sift_script, test=args.test, sacct=sacct)
                jobs["sifting"] = jid
                update_submitted_jobs_dict(jid, "sifting", sift_script, test=args.test)

    # resubmit folding jobs
    if ("folding" in args.stages) and ("sifting" in jobs.keys()) and (args.resume):
        run_fold = True
        prev_jids = jobs.get('folding', [])

        if not sacct.completed(jobs["sifting"]): 
            logging.warning(f"sifting job has state {sacct.state[jobs['sifting']]}, as sifting.batch sets off the folding scripts, skipping folding")
            run_fold = False
        elif not prev_jids:
            logging.warning("No previous jobs found for folding. This is weird. Skipping folding")
            run_fold = False

        if run_fold:
            if isinstance(prev_jids, list):  # old scheme
                ids = range(len(prev_jids))
                prev_jids_real = prev_jids
                fold_cdms = [None]*len(prev_jids)
            else:  # new scheme
                ids = prev_jids.keys()
                fold_cdms = ids
                prev_jids_real = prev_jids.values()

            for fold_id, prev_jid, fold_cdm in zip(ids, prev_jids_real, fold_cdms):
                logging.info(f"previous job found: folding {prev_jid} {sacct.state(prev_jid)}")
                submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
                if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                    logging.info(f"Skipping")
                else:
                    prepfold_sbatch_name = submitted_jobs[prev_jid]["script"]
                    slurm_logs = glob.glob(f"slurm*{prev_jid}.out")
                    if sacct.cancelled(prev_jid):
                        ignoreprepfolds = []
                    else:
                        if len(slurm_logs) != 1:
                            raise RuntimeError(f"Something weird happened, glob for slurm*{prev_jid}.out returned {slurm_logs}")
                        ignoreprepfolds = get_ignoreprepfolds_from_log(slurm_logs[0])

                    update_prepfold_sbatch(prepfold_sbatch_name, ignoreprepfolds)
                    jid = submit_afterok(prepfold_sbatch_name, test=args.test, sacct=sacct)
                    jobs["folding"][fold_id] = jid
                    update_submitted_jobs_dict(jid, "folding", prepfold_sbatch_name, test=args.test, cdm=fold_cdm)

    run_pulsarx_in_config = config["sift_fft"]["fold_options"].get("pulsarx_fold", False)
    if ("folding_pulsarx" in args.stages) and (not run_pulsarx_in_config):
        logging.warning(f"pulsarx_fold is unset/set to False in the config. Enable it and rerun sifting")
    elif ("folding_pulsarx" in args.stages) and ("sifting" in jobs.keys()) and (args.resume):
        run_fold = True
        prev_jids = jobs.get('folding_pulsarx', [])

        if not sacct.completed(jobs["sifting"]): 
            logging.warning(f"sifting job has state {sacct.state(jobs['sifting'])}, as sifting.batch sets off the folding_pulsarx scripts, skipping folding_pulsarx")
            run_fold = False
        elif not prev_jids:
            logging.warning("No previous jobs found for folding_pulsarx. This is weird. Skipping folding_pulsarx")
            run_fold = False

        if run_fold:
            if isinstance(prev_jids, list):  # old scheme
                for foldi, prev_jid in enumerate(prev_jids):
                    logging.info(f"previous job found: folding_pulsarx {prev_jid} {sacct.state(prev_jid)}")
                    submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
                    if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                        logging.info(f"Skipping")
                    else:
                        psrfold_fil_sbatch_name = submitted_jobs[prev_jid]["script"]
                        jid = submit_afterok(psrfold_fil_sbatch_name, test=args.test, sacct=sacct)
                        jobs["folding_pulsarx"][foldi] = jid
                        update_submitted_jobs_dict(jid, "folding_pulsarx", psrfold_fil_sbatch_name, test=args.test)
            else:
                prev_jid = prev_jids
                logging.info(f"previous job found: folding_pulsarx {prev_jid} {sacct.state(prev_jid)}")
                submitted_jobs[prev_jid]["status"] = sacct.state(prev_jid)
                if sacct.completed(prev_jid) or not sacct.finished(prev_jid):
                    logging.info(f"Skipping")
                else:
                    pulsarx_fold_sbatch_name = "fold_pulsarx.batch"
                    if not os.path.exists(pulsarx_fold_sbatch_name):
                        raise RuntimeError(f"fold_pulsarx.batch not find. Either some clash with old/new scheme or ran pipeline without pulsarx folding set to True in the config")

                    # update the sbatch file with and completed cdms
                    slurm_logs = glob.glob(f"slurm*{prev_jid}.out")
                    if sacct.cancelled(prev_jid):
                        ignorepulsarxfolds = []
                    else:
                        if len(slurm_logs) != 1:
                            raise RuntimeError(f"Something weird happened, glob for slurm*{prev_jid}.out returned {slurm_logs}")
                        ignorepulsarxfolds = get_ignorepulsarxfolds_from_log(slurm_logs[0])

                    update_pulsarxfold_sbatch(pulsarx_fold_sbatch_name, ignorepulsarxfolds)
                    jid = submit_afterok(pulsarx_fold_sbatch_name, test=args.test, sacct=sacct)
                    jobs["folding_pulsarx"] = jid
                    update_submitted_jobs_dict(jid, "folding_pulsarx", pulsarx_fold_sbatch_name, test=args.test)


    if args.auto:
        all_current_jobs = []
        for ky in all_stages:
            tmp = jobs.get(ky, False)
            if tmp:
                if isinstance(tmp, int):
                    all_current_jobs.append(tmp)
                elif isinstance(tmp, list):
                    all_current_jobs.extend(tmp)
                elif isinstance(tmp, dict):
                    for kyy in tmp.keys():
                        x = tmp[kyy]
                        if isinstance(x, list):
                            all_current_jobs.extend(x)
                        else:
                            all_current_jobs.append(x)
        auto_resubmit_script = write_auto_resubmit_sbatch(config, args.configfn)
        jid = submit_afternotok(auto_resubmit_script, test=args.test, sacct=sacct, dependencies=all_current_jobs)
        jobs["auto_resubmit"] = jid
        update_submitted_jobs_dict(jid, "auto_resubmit", auto_resubmit_script, test=args.test)



    if args.test:
        logging.info(f"jobs yaml:\n{jobs}")

    else:
        with open("jobs.yaml", "w") as f:
            yaml.dump(jobs, f)

        with open("submitted_jobs.yaml", "w") as f:
            yaml.dump(submitted_jobs, f)


    # . . .don;t really know how to fold PICS into this
    # would need to add the folding jobs as dependencies and they're not submitted yet
    # unfortunately can't add dependencies to already running job - slurm functionallity is there but cedar doesn't allow it
