/* 
 * Project : BSW
 * Component: /IoHwAb/IoHwAb
 * Runnable : All Runnables in SwComponent
 *****************************************************************************
 * Tool Version: ISOLAR-A/B 7.0.1
 * Author: IQU1SGH
 * Date : Wed Aug 12 12:03:12 2020
 ****************************************************************************/

#include "Rte_IoHwAb.h"
//#include "Pwm.h"
//#include "Icu.h"
#include "TestIoHwAb.h"

/*PROTECTED REGION ID(FileHeaderUserDefinedIncludes :RE_IoHwAb_Adc_StartMeasurment_func) ENABLED START */
/* Start of user defined includes  - Do not remove this comment */
/* End of user defined includes - Do not remove this comment */
/*PROTECTED REGION END */

/*PROTECTED REGION ID(FileHeaderUserDefinedConstants :RE_IoHwAb_Adc_StartMeasurment_func) ENABLED START */
/* Start of user defined constant definitions - Do not remove this comment */
/* End of user defined constant definitions - Do not remove this comment */
/*PROTECTED REGION END */

/*PROTECTED REGION ID(FileHeaderUserDefinedVariables :RE_IoHwAb_Adc_StartMeasurment_func) ENABLED START */
/* Start of user variable defintions - Do not remove this comment  */
/* End of user variable defintions - Do not remove this comment  */
/*PROTECTED REGION END */
#define ADC_NUM 5U
static Adc_ValueGroupType Adc_ResultBuffer_AdcGroup00[ADC_NUM];

#define IoHwAb_START_SEC_CODE
#include "IoHwAb_MemMap.h"
void IoHwAb_Adc_Init(void)
{

	(void)Adc_SetupResultBuffer(ADC_GROUP_0, Adc_ResultBuffer_AdcGroup00);
}

#define IoHwAb_STOP_SEC_CODE
#include "IoHwAb_MemMap.h"


#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Adc_StartMeasurment_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) AdcGroup,
		VAR(boolean, AUTOMATIC) Mode
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_IoHwAb_Adc_StartMeasurment_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */

	if(Mode == TRUE)
	{
		(void)Adc_StartGroupConversion(AdcGroup);
	}
	else
	{
		(void)Adc_StopGroupConversion(AdcGroup);

	}
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_IoHwAb_Adc_StartMeasurment_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Dio_WriteChannel_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) ChannelId,
		VAR(uint8, AUTOMATIC) Level
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_IoHwAb_Dio_WriteChannel_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_IoHwAb_Dio_WriteChannel_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	Dio_WriteChannel(ChannelId, Level);
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Icu_StartMeasurment_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) ChannelId,
		VAR(boolean, AUTOMATIC) Mode
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_IoHwAb_Icu_StartMeasurment_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_IoHwAb_Icu_StartMeasurment_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Icu_GetPeriodDutyCycle_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) ChannelId,
		P2VAR(uint8, AUTOMATIC, RTE_APPL_DATA) Period,
		P2VAR(uint16, AUTOMATIC, RTE_APPL_DATA) DutyCycle
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_IoHwAb_Icu_GetPeriodDutyCycle_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_IoHwAb_Icu_GetPeriodDutyCycle_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Dio_ReadChannel_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) ChannelId,
		P2VAR(uint8, AUTOMATIC, RTE_APPL_DATA) Level
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_IoHwAb_Dio_ReadChannel_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_IoHwAb_Dio_ReadChannel_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	*Level = Dio_ReadChannel(ChannelId);

	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Pwm_SetPeriodDutyCycle_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) ChannelId,
		VAR(uint8, AUTOMATIC) Period,
		VAR(uint16, AUTOMATIC) DutyCycle
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_IoHwAb_Pwm_SetPeriodDutyCycle_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_IoHwAb_Pwm_SetPeriodDutyCycle_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Adc_GetRawValue_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) ChannelId,
		P2VAR(uint16, AUTOMATIC, RTE_APPL_DATA) RawValue
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :PPort_IoHwAb_Adc_GetRawValue_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	//Adc_ReadGroup();

	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */

	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :PPort_IoHwAb_Adc_GetRawValue_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	uint8 index;
    while (ADC_STREAM_COMPLETED != Adc_GetGroupStatus(ADC_GROUP_0))
    {
          Adc_ReadGroup(ADC_GROUP_0, Adc_ResultBuffer_AdcGroup00);
    }
    if(ChannelId < ADC_NUM)
    {
    	*RawValue = Adc_ResultBuffer_AdcGroup00[ChannelId];
    }



	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
#define IoHwAb_START_SEC_CODE                   
#include "IoHwAb_MemMap.h"
FUNC (void , IoHwAb_CODE) RE_IoHwAb_Pwm_SetDutyCycle_func/* return value & FctID */
(
		VAR(uint8, AUTOMATIC) ChannelId,
		VAR(uint16, AUTOMATIC) DutyCycle
)
{

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_IoHwAb_Pwm_SetDutyCycle_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */
	Std_ReturnType retValue = RTE_E_OK;
	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_IoHwAb_Pwm_SetDutyCycle_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define IoHwAb_STOP_SEC_CODE                       
#include "IoHwAb_MemMap.h"
