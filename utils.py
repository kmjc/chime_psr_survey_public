import os, sys
import glob
import numpy as np
import math

# Asssumes naming convention of
# <project>_point<pointing>_DM<int(coherentDM)>_<MJD>_pow.fil

## the following few functions are dependent on the naming convention of your fil files
## these are the things to edit if using a different convention, and hopefully nothing else will break
def get_fil_name_base(pointing, config):
    """Set the file name convention here
    Currently:
        Asssumes naming convention of
        <project>_point<pointing>_DM<int(coherentDM)>_<MJD>_pow.fil
        This function returns the <project>_point<pointing> part of the name

    Input: pointing identifier, e.g. 127
           config, configuration dictionary e.g. from the psr_srvey_config.yaml"""
    return f"{config['project_name']}_point{pointing}_"


def get_fil_name_without_cDM(fil_fname):
    """
    Based on naming convention, cuts the DM<cdm> bit out of the filename
    Currently:
        Asssumes _DM<cdm>_ is the first "_DM<some_dm>_" appearing in the filename
        (Also will not work if there are no "_" after the DM)
        e.g. for
        <project>_point<pointing>_DM<int(coherentDM)>_<MJD>_pow.fil
        this function returns <project>_point<pointing>_<MJD>_pow.fil

    If there is no "_DM" in fil_fname it returns fil_fname unchanged
    """
    dirname = os.path.dirname(fil_fname)
    basename = os.path.basename(fil_fname)
    splt = basename.split("_DM")
    if len(splt) == 1:
        return fil_fname
    start = splt[0]
    ends = splt[1].split("_")
    parts = [start]
    parts.extend(ends[1:])
    basename_without_cdm = "_".join(parts)
    return os.path.join(dirname, basename_without_cdm)


def get_pointing_subdir(pointing):
    """Set the subdirectory convention for each pointing.
    Currently point<pointing>"""
    return f"point{pointing}"


def glob_fil_files(pointing, config):
    fil_name_base = get_fil_name_base(pointing, config)
    subdir = get_pointing_subdir(pointing)
    fil_fnames = glob.glob(os.path.join(subdir, fil_name_base + "*" + "_pow.fil"))
    return fil_fnames


def get_coherent_DM_from_fil_name(fil_fname, config, return_string_form=False):
    """
    Works on and file of form *_DM<cdm>_* where the <cdm> is the first DM in the name
    works whether:
        1) <cdm> is given to the precision in config["dedisp_plan"]["dmprec"]
        2) <cdm> has been rounded to an int
        (Assumes coherent DMs are far enough apart that int(coherentDM) would not give duplicates)

    OR if there's only one entry in config['coherent_dms'] it just gives that, doesn't bother searching the filename"""
    if len(config['coherent_dms']) == 1:
        if return_string_form:
            return f"{int(config['coherent_dms'][0])}"
        return config['coherent_dms'][0]

    fil_basename = os.path.basename(fil_fname)
    dm_in_fname = fil_basename[fil_basename.find("DM")+2:].split("_")[0]
    dmprec = config["dedisp_plan"]["dmprec"]

    # find things which match _DM34_ or _DM34.560_
    for cdm in config["coherent_dms"]:
        if (str(int(cdm)) == dm_in_fname) or (f"{cdm:.{dmprec}f}" in dm_in_fname):
            if return_string_form:
                # this doesn't work for e.g. stuff_DM34.560.fdmt.yaml
                return dm_in_fname
            else:
                return cdm
    raise AttributeError(
        f"did not find DM matching {dm_in_fname} in coherent DMs {config['coherent_dms']}"
    )

# Not very helpful anymore. won't work on downsampled/brute-forced filterbanks
def get_mjd_from_fil_name(fil_fname, mjd_index=3):
    """mjd_index = index of mjd part if do a split("_") on the os.path.basename(fil_fname)
    returns mjd as string"""
    return os.path.basename(fil_fname).split("_")[mjd_index]

def get_mjd_from_fil_name2(fil_fname):
    """Tries to find mjd by looking for 5 digit integers which start with 5 or 6
    Not bulletproof!"""
    splt = os.path.basename(fil_fname).split("_")
    for x in splt:
        try:
            tmp = int(x)
            if x[0] == "5" or x[0] == "6":
                return x
        except ValueError:
            continue
    raise RuntimeError(f"No MJD could be extracted from {fil_fname}")

def get_prepsub_template(dm_str):
    """Stores name convention for prepsubband template"""
    return f"list_prepsubband_tasks_predownsampled_DM{dm_str}.txt"


def sbatch_email(email = "", notify_if_fail=False, notify_if_end=False, notify_if_start=False):
    if notify_if_end or notify_if_fail or notify_if_start:
        if email == "":
            raise AttributeError("No email address supplied")
        out_str = f"\n#SBATCH --mail-user={email}"
        mailcodes = []
        if notify_if_start:
            mailcodes.append("BEGIN")
        if notify_if_end:
            mailcodes.append("END")
        if notify_if_fail:
            mailcodes.append("FAIL")
        out_str += f"\n#SBATCH --mail-type={','.join(mailcodes)}"
    else:
        out_str = ""
    return out_str

def sbatch_email_from_config(config, code):
    email = config["slurm"].get("email", "")

    fail_codes = config["slurm"].get("notify_if_fail", [])
    end_codes = config["slurm"].get("notify_if_end", [])
    start_codes = config["slurm"].get("notify_if_start", [])

    notify_if_fail = (code in fail_codes or "all" in fail_codes)
    notify_if_end = (code in end_codes or "all" in end_codes)
    notify_if_start = (code in start_codes or "all" in start_codes)

    return sbatch_email(email=email, notify_if_fail=notify_if_fail, notify_if_end=notify_if_end, notify_if_start=notify_if_start)

# added recently:
#### SLURM SCRIPT ASSEMBLY
def sbatch_preamble(
    account, time_req, memory, jobname, email="", mail_end=False, mail_fail=False, mail_start=False, tmpmem=""
):
    out_str = f"""#!/bin/bash
#SBATCH --account={account}
#SBATCH --export=NONE
#SBATCH --time={time_req}
#SBATCH --mem={memory}
"""
    if tmpmem:
        out_str += f"#SBATCH --tmp={tmpmem}\n"
    out_str += f"""#SBATCH --cpus-per-task=1
#SBATCH --job-name={jobname}
#SBATCH --output=%x-%j.out
#SBATCH --error=%x-%j.err
"""
    out_str += sbatch_email(email = email, notify_if_fail=mail_fail, notify_if_end=mail_end, notify_if_start=mail_start)

    return out_str + "\n"

def sbatch_preamble_most_from_config(time_req, memory, jobname, config, tmpmem="", cpus=1, mailcode=None, slurmoutbase="%x-%j"):
    """
    Get account and email settings from config
    mailcode is the code to search for in config['slurm']['notify_if_fail'] etc lists
    If no mailcode given, will assume script is called <mailcode>_bash_maker.py and use that

    if cpus=1 (default) memory is passed in as --mem, otherwise it's treated as ---mem-per-cpu

    slurm out and err files are written to {slurmoutbase}.out or .err %x=jobname %j=jobid, see slurm docs for more options
    """
    account=config["slurm"]["account"]

    out_str = f"""#!/bin/bash
#SBATCH --account={account}
#SBATCH --export=NONE
#SBATCH --time={time_req}
"""
    if cpus == 1:
        out_str += f"#SBATCH --mem={memory}\n"
    elif cpus > 1:
        out_str += f"#SBATCH --mem-per-cpu={memory}\n"
    else:
        raise RuntimeError(f"cpus ({cpus}) must be an integer >1")

    if tmpmem:
        out_str += f"#SBATCH --tmp={tmpmem}\n"
    out_str += f"""#SBATCH --cpus-per-task={cpus}
#SBATCH --job-name={jobname}
#SBATCH --output={slurmoutbase}.out
#SBATCH --error={slurmoutbase}.err
"""

    if mailcode is None:
        mailcode = os.path.basename(sys.argv[0]).split("_bash_maker.py")[0]  # get the x in <x>_bash_maker.py

    out_str += sbatch_email_from_config(config, mailcode)

    return out_str + "\n"

def sbatch_pythonpath(config):
    """Add anything needed to PYTHONPATH"""
    out_str =  f"\n\n# add things to PYTHONPATH\nexport PYTHONPATH=$PYTHONPATH:{config['bits_and_pieces_dir']}:{config['fdmt_dir']}\n"
    return out_str

def sbatch_modules_env(use="", modules=[], env=""):
    out_str = ""
    if modules:
        out_str += "\n# load modules\n"
        if isinstance(modules, str):
            modules = [modules]
    if use:
        out_str += f"module use {use}\n"
    if modules:
        for module in modules:
            out_str += f"module load {module}\n"
    if env:
        if "/bin/activate" not in env:
            env = os.path.join(env, "bin/activate")
        out_str += f"\n# load virtualenv\nsource {env}\n"
    return out_str


def sbatch_modules_env_from_specific_config(specific_config, envs, modulefiles):
    env_name = specific_config.get("env", "")
    if env_name == "":
        env = ""
    else:
        env = envs[env_name]

    module_use_name = specific_config.get("module_use", "")
    if module_use_name == "":
        module_use = ""
    else:
        module_use = modulefiles[module_use_name]


    out_str = sbatch_modules_env(
        use=module_use,
        modules=specific_config.get("modules", []),
        env=env,
    )
    return out_str


def echo_date_cmd(cmd, srun=False):
    """Wrap a command so what happens is
    echo `date`
    echo command
    command
    echo `date`
    If srun = True then 'command' line is instead 'srun command'
    # srun does not play nice with virtualenv
    """
    out_str = f'\necho `date`\necho "{cmd}"\n'
    if srun:
        out_str += "srun "
    out_str += f"{cmd}\necho `date`\n"
    return out_str

def echo_cmd(cmd, srun=False):
    """Wrap a command so what happens is
    echo command
    command
    If srun = True then 'command' line is instead 'srun command'
    # nb having issues with that and virtualenv
    """
    out_str = f'\necho "{cmd}"\n'
    if srun:
        out_str += "srun "
    out_str += f"{cmd}\n"
    return out_str

def dict_to_cmd_line_format(adict):
    """takes 'key: value' to '-key value'"""
    options = []
    for akey in list(adict.keys()):
        if adict[akey] is None:
            options.append(f"-{akey}")
        elif isinstance(adict[akey], bool):
            if adict[akey]:
                options.append(f"-{akey}")
        else:
            options.append(f"-{akey} {adict[akey]}")
    return " ".join(options)

def dict_to_argparse_format(adict):
    """takes 'key: value' to '--key value'"""
    options = []
    for akey in list(adict.keys()):
        if isinstance(adict[akey], bool):
            if adict[akey]:
                options.append(f"--{akey}")
        else:
            options.append(f"--{akey} {adict[akey]}")
    return " ".join(options)

def get_massaged_basename(fil_filename):
    "strips out excess DM* and t* parts of filename"
    filename = fil_filename[:-4]
    splt = filename.split("_")
    idx = [0]
    for i in range(1,len(splt)):
        if splt[i][:2] != "DM" and splt[i][0] != "t":
            idx.append(i)
    massaged = [splt[b] for b in idx]
    return "_".join(massaged)



def hms_to_hours(hms):
    "convert hh:mm:ss string to a number of hours"
    splt = hms.split(":")
    h = float(splt[0])
    m = float(splt[1])
    s = float(splt[2])
    return h + m/60 + s/60/60

def hours_to_hms(hours):
    """convert number of hours to hh:mm:ss string
    rounds up to whole minutes"""
    h = int(hours // 1)
    m = int(((hours - h)*60) // 1)
    s = int((((hours - h)*60 - m)*60) // 1)
    if s > 0:
        m += 1
    lst = [str(h).zfill(2), str(m).zfill(2), '00']
    return ":".join(lst)

def or_exit_with_message(message):
    return f'|| {{ echo "{message}"; exit 1; }}'

def string_commands_together(cmd_list, failure_message="Everything is GARBAGE", connector=" &&\n", add_echodate=True, dontecho=[]):
    """
    For bash scripts
    String commands in cmd_list together chained with connector
    (it's a straight <connector>.join so include any spaces and newlines you want)
    and if fails then print failure_message and exit 1

    if add_echodate then date & echo each command before running it

    if there is a " in the command then the echo will be wrapped in '
    if there is a ' in the command then the echo will be wrapped in "
    if there's both then no wrapping

    don't echo is if don't want to echo one or more commands (e.g. if echoing it would run it!)
    and is a list of indices in cmd_list which you do not want to echo
    """
    def _echo_cmd(cmd):
        if "'" in cmd:
            if '"' in cmd:
                print("Warning: both single and double quotes are in command, echo will not be wrapped in quotes, might do odd stuff")
                return f'echo {cmd}'
            return f'echo "{cmd}"'
        elif '"' in cmd:
            return f"echo '{cmd}'"
        else:
            return  f"echo {cmd}"
    if isinstance(dontecho, int):
        dontecho = [dontecho]
    if add_echodate:
        cmd_list_tmp = []
        for i, cmd in enumerate(cmd_list):
            cmd_list_tmp.append("echo `date`")
            if i not in dontecho:
                cmd_list_tmp.append(_echo_cmd(cmd))
            cmd_list_tmp.append(cmd)
        cmd_list_tmp.append("echo `date`")
        cmd_list = cmd_list_tmp

    connect = f" {connector}"
    out_str = connect.join(cmd_list)
    out_str += f" {or_exit_with_message(failure_message)}\n"

    return out_str

# utils for sbatch time strings
def parse_time_str(timestr):
    splt = timestr.split(":")
    h = int(splt[0])
    m = int(splt[1])
    s = int(splt[2])
    return h + m/60 + s/60/60

def time_to_sbatch_str(duration):
    h = int(duration // 1)
    m = int((duration - h)*60 // 1)
    s = (duration - h - m/60)*3600 //1
    if s:
        m+=1

    # round up to nearest 10min
    if m % 10:
        m = int((m//10 + 1)*10)
        if m == 60:
            h += 1
            m = 0
    else:
        m = int(m)
    return f"{str(h).zfill(2)}:{str(m).zfill(2)}:00"

def parse_mem_str(memstr):
    unit = memstr[-1]
    memory = int(memstr[:-1])
    unit_conversions = {
        "K": 1E3,
        "M": 1E6,
        "G": 1E9,
        "T": 1E12,
    }
    return memory*unit_conversions[unit]

def mem_to_sbatch_str(mem):
    # note divisions are based on personal preference.
    # want 8G to be 8000M
    if mem == 0:
        return "0"
    if 0 < mem < 1E7:
        div = 1E3
        unit = "K"
    if 1E7 <= mem < 1E10:
        div = 1E6
        unit = "M"
    if 1E10 <= mem < 1E12:
        div = 1E9
        unit = "G"
    if 1E12 <= mem:
        div = 1E12
        unit = "T"

    mem_out = int( mem // div )
    if mem % div:
        mem_out += 1
    return f"{mem_out}{unit}"

def get_good_flo_fhi(numharm, tsamp, min_bins=24, max_p=15):
    """
    Get accelsearch -flo and -fhi parameters for a search where want:
    Candidates with periods of at least <min_bins> bins
    Candidates with a maximum period of <max_p>
    
    numharm = -numharm using for accelsearch
    tsamp = sampling time (in seconds) of the data

    This function makes sure the whole parameter space from
    min_bins*tsamp to max_p is searched in every harmonic sum.
    This means the non-max-numharm searches will have a much bigger 
    phase space to search.
    """
    min_p = tsamp*min_bins
    print(f"Minimum period for {min_bins} bins is {min_p}")
    highest_f = 1/min_p
    lowest_f = 1/max_p
    
    fhi = highest_f*numharm
    flo = lowest_f
    
    fhi = round_sensibly(fhi, direction="up")
    flo = round_sensibly(flo, direction="down")
    
    search_freq_ranges(flo=flo, fhi=fhi, numharm=numharm)
    print("")
    search_period_ranges(flo=flo, fhi=fhi, numharm=numharm, tsamp=tsamp)
    return dict(flo=flo, fhi=fhi)

####### additional accelsearch functions/helpers for get_good_flo_fhi #######
def largest_search_period(numharm=8, flo=1.0, verbose=True):
    """
    accelsearch pars helper
    Get longest search period for given -numharm -flo
    (Defaults are set to default presto values)
    """
    # longest period = lowest freq
    harms = 2**np.arange(int(math.log2(numharm))+1)
    out = {}
    for harm in harms:
        low_f = flo/harm
        out[harm] = 1/low_f
        if verbose:
            print(f"For numharm {harm} the longest period is {1/low_f} s ({low_f} Hz)")
    return out
        
def smallest_search_period(numharm=8, fhi=10000.0, verbose=True):
    """
    accelsearch pars helper
    Get smallest search period for given -numharm -fhi
    (Defaults are set to default presto values)
    """
    # smallest period = highest freq
    harms = 2**np.arange(int(math.log2(numharm))+1)
    out = {}
    for harm in harms:
        hi_f = fhi/harm
        out[harm] = 1/hi_f
        if verbose:
            print(f"For numharm {harm} the smallest period is {1/hi_f} s ({hi_f} Hz)")
    return out
    
def largest_search_freq(numharm=8, fhi=10000.0, verbose=True):
    """
    accelsearch pars helper
    Get largest search freq for given -numharm -fhi
    (Defaults are set to default presto values)
    """
    harms = 2**np.arange(int(math.log2(numharm))+1)
    out = {}
    for harm in harms:
        hi_f = fhi/harm
        out[harm] = hi_f
        if verbose:
            print(f"For numharm {harm} the largest freq is {hi_f} Hz ({1/hi_f} s)")
    return out
        
def smallest_search_freq(numharm=8, flo=1.0, verbose=True):
    """
    accelsearch pars helper
    Get smallest search freq for given -numharm -flo
    (Defaults are set to default presto values)
    """
    harms = 2**np.arange(int(math.log2(numharm))+1)
    out = {}
    for harm in harms:
        low_f = flo/harm
        out[harm] = low_f
        if verbose:
            print(f"For numharm {harm} the smallest freq is {low_f} Hz ({1/low_f} s)")
    return out

def search_freq_ranges(numharm=8, flo=1.0, fhi=10000.0):
    """
    accelsearch pars helper
    Print the frequency ranges being searched for a given -numharm -flo -fhi
    (Defaults are set to default presto values)
    """
    harms = 2**np.arange(int(math.log2(numharm))+1)
    low_fs = smallest_search_freq(numharm=numharm, flo=flo, verbose=False)
    hi_fs = largest_search_freq(numharm=numharm, fhi=fhi, verbose=False)
    for harm in harms:
        print(f"For numharm {harm}, searching frequencies {low_fs[harm]} - {hi_fs[harm]} Hz")
    
def search_period_ranges(numharm=8, flo=1.0, fhi=10000.0, tsamp=None):
    """
    accelsearch pars helper
    Print the period ranges being searched for a given -numharm -flo -fhi
    If tsamp is given, this will also be expressed in terms of bins
    (Defaults are set to default presto values)
    """
    harms = 2**np.arange(int(math.log2(numharm))+1)
    low_ps = smallest_search_period(numharm=numharm, fhi=fhi, verbose=False)
    hi_ps = largest_search_period(numharm=numharm, flo=flo, verbose=False)
    for harm in harms:
        outstr = f"For numharm {harm}, searching periods {low_ps[harm]} - {hi_ps[harm]} s"
        if tsamp is not None:
            outstr += f" ({low_ps[harm]/tsamp} - {hi_ps[harm]/tsamp} bins)"
        print(outstr)

# from https://kodify.net/python/math/round-decimals/
def round_decimals_up(number:float, decimals:int=2):
    """
    Returns a value rounded up to a specific number of decimal places.
    """
    if not isinstance(decimals, int):
        raise TypeError("decimal places must be an integer")
    elif decimals < 0:
        raise ValueError("decimal places has to be 0 or more")
    elif decimals == 0:
        return math.ceil(number)

    factor = 10 ** decimals
    return math.ceil(number * factor) / factor

# from https://kodify.net/python/math/round-decimals/
def round_decimals_down(number:float, decimals:int=2):
    """
    Returns a value rounded down to a specific number of decimal places.
    """
    if not isinstance(decimals, int):
        raise TypeError("decimal places must be an integer")
    elif decimals < 0:
        raise ValueError("decimal places has to be 0 or more")
    elif decimals == 0:
        return math.floor(number)

    factor = 10 ** decimals
    return math.floor(number * factor) / factor

def round_sensibly(number, direction="up", extradps=5):
    """
    round up or down depending on <direction>
    round to <extradps> decimal places if <number> has a magnitude >1
    if <number>'s magnitude is <1 it rounds to the decimal place of the first significant figure + <extradps>
    e.g. is extradps=3 and direction="up"
    8797.98797987 -> 8797.988
    0.00002344234 -> 0.00002345
    -0.00002344234 -> -0.00002344
    """
    if direction not in ["up", "down"]:
        raise AttributeError(f"direction {direction} must be either 'up' or 'down'")
        
    mag_num = abs(number)
    if mag_num >= 1:
        ndps = extradps
    else:
        first_dp = math.ceil(-math.log10(mag_num))
        ndps = first_dp + extradps
    
    if direction == "up":
        return round_decimals_up(number, decimals=ndps)    
    if direction == "down":
        return round_decimals_down(number, decimals=ndps)

#############################################################################


def sort_list(list1, list2):
    "sort list1 according to values in list2"
    zipped_pairs = zip(list2, list1)
 
    z = [x for _, x in sorted(zipped_pairs)]
 
    return z

####

class DedispersionMethod(object):
    def __init__(self, method):
        acceptable_methods = ["pulsarx", "fdmt", "prepsubband", "pyfdmt"]
        if method not in acceptable_methods:
            raise AttributeError(f"{method} is not an acceptable dedispersion method {acceptable_methods}")
        self.method = method

    @classmethod
    def from_config(cls, config):
        return cls(config.get("dedisp_method", "fdmt"))

    @property
    def fdmt(self):
        return self.method == "fdmt"

    @property
    def pulsarx(self):
        return self.method == "pulsarx"

    @property
    def prepsubband(self):
        return self.method == "prepsubband"
    
    @property
    def pyfdmt(self):
        return self.method == "pyfdmt"
