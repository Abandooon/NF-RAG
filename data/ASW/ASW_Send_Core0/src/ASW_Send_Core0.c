/* 
 * Project : BSW
 * Component: /ASW_Send_Core0/ASW_Send_Core0
 * Runnable : All Runnables in SwComponent
 *****************************************************************************
 * Tool Version: ISOLAR-A/B 7.0.1
 * Author: HPE2SGH
 * Date : Tue Aug 18 16:03:58 2020
 ****************************************************************************/

#include "Rte_ASW_Send_Core0.h"

/*PROTECTED REGION ID(FileHeaderUserDefinedIncludes :SWC_Send_RE_1000ms_func) ENABLED START */
/* Start of user defined includes  - Do not remove this comment */
/* End of user defined includes - Do not remove this comment */
/*PROTECTED REGION END */

/*PROTECTED REGION ID(FileHeaderUserDefinedConstants :SWC_Send_RE_1000ms_func) ENABLED START */
/* Start of user defined constant definitions - Do not remove this comment */
/* End of user defined constant definitions - Do not remove this comment */
/*PROTECTED REGION END */

/*PROTECTED REGION ID(FileHeaderUserDefinedVariables :SWC_Send_RE_1000ms_func) ENABLED START */
/* Start of user variable defintions - Do not remove this comment  */
/* End of user variable defintions - Do not remove this comment  */
/*PROTECTED REGION END */
#define ASW_Send_Core0_START_SEC_CODE                   
#include "ASW_Send_Core0_MemMap.h"
FUNC (void, ASW_Send_Core0_CODE) SWC_Send_RE_1000ms_func/* return value & FctID */
(
		void
)
{

	uint32 write1;
	Std_ReturnType retWrite1;

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :SWC_Send_RE_1000ms_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */
	retWrite1 = Rte_Write_PPort_Send_u32_uint32(write1);

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :SWC_Send_RE_1000ms_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define ASW_Send_Core0_STOP_SEC_CODE                       
#include "ASW_Send_Core0_MemMap.h"
#define ASW_Send_Core0_START_SEC_CODE                   
#include "ASW_Send_Core0_MemMap.h"
FUNC (void, ASW_Send_Core0_CODE) SWC_Send_RE_2ms_func/* return value & FctID */
(
		void
)
{

	uint8 write1;
	Std_ReturnType retWrite1;

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :SWC_Send_RE_2ms_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */
	retWrite1 = Rte_Write_PPort_Send_u8_uint8(write1);

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :SWC_Send_RE_2ms_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define ASW_Send_Core0_STOP_SEC_CODE                       
#include "ASW_Send_Core0_MemMap.h"
