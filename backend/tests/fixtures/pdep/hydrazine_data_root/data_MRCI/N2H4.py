#!/usr/bin/env python3
# encoding: utf-8

bonds = {'H-N': 4, 'N-N': 1}

externalSymmetry = 2

spinMultiplicity = 1

opticalIsomers = 2

energy = Log('/home/author/PES/data_MRCI/N2H4/sp.out')

geometry = Log('/home/author/PES/data_MRCI/N2H4/freq.out')

frequencies = Log('/home/author/PES/data_MRCI/N2H4/freq.out')



rotors = [HinderedRotor(scanLog=Log('/home/author/PES/data_MRCI/N2H4/scan.out'), pivots=[1, 2], top=[1, 3, 4], symmetry=1, fit='fourier')]
