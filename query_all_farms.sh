#!/bin/bash

# use like
# ./query_all_farms.sh *.fdmt.yaml
module load meta-farm

for fdmtfile in "$@"
do
    farmdir=${fdmtfile%.fdmt.yaml}
    if [ -d "${farmdir}" ]; then
        echo "Querying ${fdmtfile} farm"
        cd ${farmdir}
        query.run
        cd ..
    else
        echo "No farm found for ${fdmtfile}"
    fi
done
