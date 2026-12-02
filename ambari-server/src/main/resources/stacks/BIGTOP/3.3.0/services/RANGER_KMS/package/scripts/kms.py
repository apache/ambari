#!/usr/bin/env python3
"""
Licensed to the Apache Software Foundation (ASF) under one
or more contributor license agreements.  See the NOTICE file
distributed with this work for additional information
regarding copyright ownership.  The ASF licenses this file
to you under the Apache License, Version 2.0 (the
"License"); you may not use this file except in compliance
with the License.  You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

"""

import glob
import os
import json
from ambari_commons.db_connection_helper import verify_db_connection
import urllib.request, urllib.error, base64
from datetime import datetime
from resource_management.core.resources.system import Directory, Execute, File, Link
from resource_management.core.signal_utils import TerminateStrategy
from resource_management.libraries.resources.xml_config import XmlConfig
from resource_management.libraries.resources.modify_properties_file import (
  ModifyPropertiesFile,
)
from resource_management.core.source import DownloadSource, Template, InlineTemplate
from resource_management.core.exceptions import Fail
from resource_management.core.logger import Logger
from resource_management.libraries.functions.is_empty import is_empty
from resource_management.libraries.functions.default import default
from resource_management.libraries.functions.format import format
from resource_management.libraries.functions.generate_logfeeder_input_config import (
  generate_logfeeder_input_config,
)
from resource_management.libraries.functions.ranger_functions import Rangeradmin
from resource_management.libraries.functions.ranger_functions_v2 import RangeradminV2
from resource_management.libraries.functions.ranger_admin_client import RangerAdminClient
from ambari_commons.credential_store_helper import (
  create_password_in_credential_store,
)
from resource_management.libraries.functions.setup_ranger_plugin_xml import (
  setup_ranger_plugin_keystore,
)
from resource_management.libraries.functions.decorator import safe_retry
import re
import time
import socket
from kms_utils import ranger_service_api_url, validate_ranger_url


def password_validation(password, key):
  if not isinstance(password, str) or password.strip() == "":
    raise Fail(
      f"Blank password is not allowed for {key} property. Please enter valid password."
    )
  Logger.info("Password validated")


def setup_kms_db(stack_version=None):
  import params

  ranger_kms_setup_marker = params.ranger_kms_setup_marker
  if os.path.exists(ranger_kms_setup_marker):
    return

  if params.has_ranger_admin:
    kms_home = params.kms_home

    if stack_version is not None:
      kms_home = format("{stack_root}/{stack_version}/ranger-kms")

    password_validation(params.kms_master_key_password, "KMS master key")

    copy_jdbc_connector(kms_home)

    env_dict = {"RANGER_KMS_HOME": kms_home, "JAVA_HOME": params.java_home}
    if params.db_flavor.lower() == "sqla":
      env_dict = {
        "RANGER_KMS_HOME": kms_home,
        "JAVA_HOME": params.java_home,
        "LD_LIBRARY_PATH": params.ld_library_path,
      }

    if params.create_db_user:
      Logger.info("Setting up Ranger KMS DB and DB User")
      Execute(
        ("/usr/bin/ambari-python-wrap", os.path.join(kms_home, "dba_script.py"), "-q"),
        environment=env_dict,
        logoutput=True,
        user=params.kms_user,
        tries=5,
        try_sleep=10,
        timeout=120,
        timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
      )
    else:
      Logger.info(
        "Separate DBA property not set. Assuming Ranger KMS DB and DB User exists!"
      )
    Execute(
      ("/usr/bin/ambari-python-wrap", os.path.join(kms_home, "db_setup.py")),
      environment=env_dict,
      logoutput=True,
      user=params.kms_user,
      tries=5,
      try_sleep=10,
      timeout=120,
      timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
    )

    File(
      ranger_kms_setup_marker, owner=params.kms_user, group=params.kms_group, mode=0o640
    )


def setup_java_patch():
  import params

  if params.has_ranger_admin:
    kms_home = params.kms_home
    env_dict = {"RANGER_KMS_HOME": kms_home, "JAVA_HOME": params.java_home}
    if params.db_flavor.lower() == "sqla":
      env_dict = {
        "RANGER_KMS_HOME": kms_home,
        "JAVA_HOME": params.java_home,
        "LD_LIBRARY_PATH": params.ld_library_path,
      }

    Execute(
      (
        "/usr/bin/ambari-python-wrap",
        os.path.join(kms_home, "db_setup.py"),
        "-javapatch",
      ),
      environment=env_dict,
      logoutput=True,
      user=params.kms_user,
      tries=5,
      try_sleep=10,
      timeout=120,
      timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
    )

    kms_lib_path = params.kms_lib_path
    files = os.listdir(kms_lib_path)
    hadoop_jar_files = []

    for x in files:
      if x.startswith("hadoop-common") and x.endswith(".jar"):
        hadoop_jar_files.append(x)

    if len(hadoop_jar_files) != 0:
      for f in hadoop_jar_files:
        Execute(
          (
            format("{java_home}/bin/jar"),
            "-uf",
            format("{kms_lib_path}/{f}"),
            format(
              "{kms_home}/ews/webapp/META-INF/services/org.apache.hadoop.crypto.key.KeyProviderFactory"
            ),
          ),
          timeout=120,
          timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
        )

        File(format("{kms_lib_path}/{f}"), owner="root", group="root")


def do_keystore_setup(cred_provider_path, credential_alias, credential_password):
  import params

  if cred_provider_path is not None:
    file_path = format("jceks://file{cred_provider_path}")
    create_password_in_credential_store(
      credential_alias,
      file_path,
      params.cred_lib_path,
      params.ambari_java_home,
      None,
      credential_password,
    )

    File(
      cred_provider_path,
      owner=params.kms_user,
      group=params.kms_group,
      only_if=lambda: os.path.exists(cred_provider_path),
      mode=0o640,
    )

    dot_jceks_crc_file_path = os.path.join(
      os.path.dirname(cred_provider_path),
      "." + os.path.basename(cred_provider_path) + ".crc",
    )

    File(
      dot_jceks_crc_file_path,
      owner=params.kms_user,
      group=params.kms_group,
      only_if=lambda: os.path.exists(dot_jceks_crc_file_path),
      mode=0o640,
    )


def prepare_tomcat_runtime(params):
  descriptors = [
    os.path.join(params.kms_home, "ews", "webapp", directory, filename)
    for directory, filename in (("META-INF", "context.xml"), ("WEB-INF", "web.xml"))
  ]
  if any(os.path.islink(path) or not os.path.isfile(path) for path in descriptors):
    raise Fail("Packaged Ranger KMS Tomcat descriptors must be regular files")
  for path in descriptors:
    File(path, owner=params.kms_user, group=params.kms_group, mode=0o600)
  Directory(
    os.path.join(params.kms_home, "ews", "work"),
    owner=params.kms_user,
    group=params.kms_group,
    mode=0o750,
    create_parents=True,
  )


def kms(upgrade_type=None):
  import params

  if params.ranger_kms_ssl_enabled:
    password_validation(
      params.ranger_kms_ssl_passwd, "Ranger KMS HTTPS keystore"
    )

  if params.has_ranger_admin:
    prepare_tomcat_runtime(params)
    Directory(
      format(
        "{kms_home}/ews/webapp/META-INF/services/org.apache.hadoop.crypto.key.KeyProviderFactory"
      ),
      mode=0o755,
      owner="root",
      group="root",
      recursive_ownership=True,
      create_parents=True,
    )

    Directory(
      params.kms_conf_dir,
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o750,
      create_parents=True,
    )

    Directory("/etc/security/serverKeys", create_parents=True, cd_access="a")

    Directory(
      "/etc/ranger/kms",
      create_parents=True,
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o750,
    )

    copy_jdbc_connector(params.kms_home)

    File(
      format("/usr/lib/ambari-agent/{check_db_connection_jar_name}"),
      content=DownloadSource(format("{jdk_location}/{check_db_connection_jar_name}")),
      mode=0o644,
    )

    cp = format("{check_db_connection_jar}")
    if params.db_flavor.lower() == "sqla":
      cp = cp + os.pathsep + format("{params.kms_lib_path}/sajdbc4.jar")
    else:
      path_to_jdbc = format("{params.kms_lib_path}/{jdbc_jar_name}")
      if not os.path.isfile(path_to_jdbc):
        path_to_jdbc = (
          format("{kms_home}/ews/lib/")
          + params.default_connectors_map[params.db_flavor.lower()]
          if params.db_flavor.lower() in params.default_connectors_map
          else None
        )
        if not os.path.isfile(path_to_jdbc):
          path_to_jdbc = format("{params.kms_lib_path}/") + "*"
          error_message = (
            "Error! Sorry, but we can't find jdbc driver with default name "
            + params.default_connectors_map[params.db_flavor]
            + " in ranger kms lib dir. So, db connection check can fail. Please run 'ambari-server setup --jdbc-db={db_name} --jdbc-driver={path_to_jdbc} on server host.'"
          )
          Logger.error(error_message)

      cp = cp + os.pathsep + path_to_jdbc

    env_dict = {}
    if params.db_flavor.lower() == "sqla":
      env_dict = {"LD_LIBRARY_PATH": params.ld_library_path}

    verify_db_connection(
      format("{ambari_java_home}/bin/java"),
      cp,
      params.ranger_kms_jdbc_connection_url,
      params.db_user,
      params.db_password,
      params.ranger_kms_jdbc_driver,
      environment=env_dict,
      tries=5,
      try_sleep=10,
    )

    if (
      params.xa_audit_db_is_enabled
      and params.driver_source is not None
      and not params.driver_source.endswith("/None")
    ):
      if params.xa_previous_jdbc_jar and os.path.isfile(params.xa_previous_jdbc_jar):
        File(params.xa_previous_jdbc_jar, action="delete")

      File(
        params.downloaded_connector_path,
        content=DownloadSource(params.driver_source),
        mode=0o644,
      )

      Execute(
        (
          "cp",
          "--remove-destination",
          params.downloaded_connector_path,
          params.driver_target,
        ),
        path=["/bin", "/usr/bin/"],
        sudo=True,
        timeout=60,
        timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
      )

      File(params.driver_target, mode=0o644)

    Directory(
      os.path.join(params.kms_home, "ews", "webapp", "WEB-INF", "classes", "lib"),
      mode=0o755,
      owner="root",
      group="root",
    )

    Directory(
      params.ranger_kms_pid_dir,
      mode=0o755,
      owner=params.kms_user,
      group=params.kms_group,
      cd_access="a",
      create_parents=True,
    )

    Directory(
      params.kms_log_dir,
      owner=params.kms_user,
      group=params.kms_group,
      cd_access="a",
      create_parents=True,
      mode=0o755,
    )

    generate_logfeeder_input_config(
      "ranger-kms", Template("input.config-ranger-kms.json.j2", extra_imports=[default])
    )

    File(
      format("{kms_conf_dir}/ranger-kms-env.sh"),
      content=InlineTemplate(params.kms_env_content),
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o755,
    )

    Link("/usr/bin/ranger-kms", to=os.path.join(params.kms_home, "ranger-kms"))

    File("/usr/bin/ranger-kms", mode=0o755)

    Link(
      "/usr/bin/ranger-kms-services.sh",
      to=os.path.join(params.kms_home, "ranger-kms"),
    )

    File("/usr/bin/ranger-kms-services.sh", mode=0o755)

    do_keystore_setup(
      params.credential_provider_path, params.jdbc_alias, params.db_password
    )
    do_keystore_setup(
      params.credential_provider_path,
      params.masterkey_alias,
      params.kms_master_key_password,
    )
    if params.stack_support_kms_hsm and params.enable_kms_hsm:
      do_keystore_setup(
        params.credential_provider_path,
        params.hms_partition_alias,
        str(params.hms_partition_passwd),
      )
    if params.stack_supports_ranger_kms_ssl and params.ranger_kms_ssl_enabled:
      do_keystore_setup(
        params.ranger_kms_cred_ssl_path,
        params.ranger_kms_ssl_keystore_alias,
        params.ranger_kms_ssl_passwd,
      )
    if (
      params.enable_kms_keysecure
      and not is_empty(params.keysecure_login_password)
      and params.keysecure_login_password != "_"
    ):
      do_keystore_setup(
        params.credential_provider_path,
        params.keysecure_login_password_alias,
        params.keysecure_login_password,
      )

    # remove plain-text password from xml configs
    dbks_site_copy = {}
    dbks_site_copy.update(params.config["configurations"]["dbks-site"])

    for prop in params.dbks_site_password_properties:
      if prop in dbks_site_copy:
        dbks_site_copy[prop] = "_"

    XmlConfig(
      "dbks-site.xml",
      conf_dir=params.kms_conf_dir,
      configurations=dbks_site_copy,
      configuration_attributes=params.config["configurationAttributes"]["dbks-site"],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    ranger_kms_site_copy = {}
    ranger_kms_site_copy.update(params.config["configurations"]["ranger-kms-site"])
    if params.stack_supports_ranger_kms_ssl:
      # remove plain-text password from xml configs
      for prop in params.ranger_kms_site_password_properties:
        if prop in ranger_kms_site_copy:
          ranger_kms_site_copy[prop] = "_"

    XmlConfig(
      "ranger-kms-site.xml",
      conf_dir=params.kms_conf_dir,
      configurations=ranger_kms_site_copy,
      configuration_attributes=params.config["configurationAttributes"][
        "ranger-kms-site"
      ],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    kms_site_copy = {}
    kms_site_copy.update(params.config["configurations"]["kms-site"])

    if "hadoop.kms.ha.authentication.kerberos.keytab" in kms_site_copy:
      kms_site_copy["hadoop.kms.authentication.kerberos.keytab"] = kms_site_copy[
        "hadoop.kms.ha.authentication.kerberos.keytab"
      ]

    XmlConfig(
      "kms-site.xml",
      conf_dir=params.kms_conf_dir,
      configurations=kms_site_copy,
      configuration_attributes=params.config["configurationAttributes"]["kms-site"],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    File(
      os.path.join(params.kms_conf_dir, "kms-log4j.properties"),
      owner=params.kms_user,
      group=params.kms_group,
      content=InlineTemplate(params.kms_log4j),
      mode=0o644,
    )

    File(
      format("{params.kms_conf_dir}/kms-logback.xml"),
      content=InlineTemplate(params.kms_logback_content),
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    # core-site.xml linking required by setup for HDFS encryption
    XmlConfig(
      "core-site.xml",
      conf_dir=params.kms_conf_dir,
      configurations=params.config["configurations"]["core-site"],
      configuration_attributes=params.config["configurationAttributes"]["core-site"],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
      xml_include_file=params.mount_table_xml_inclusion_file_full_path,
    )

    if params.mount_table_content:
      File(
        params.mount_table_xml_inclusion_file_full_path,
        owner=params.kms_user,
        group=params.kms_group,
        content=params.mount_table_content,
        mode=0o644,
      )


def copy_jdbc_connector(kms_home):
  import params

  path_to_jdbc = format("{params.kms_lib_path}/{jdbc_jar_name}")
  if not os.path.isfile(path_to_jdbc):
    path_to_jdbc = (
      format("{params.kms_lib_path}/")
      + params.default_connectors_map[params.db_flavor.lower()]
      if params.db_flavor.lower() in params.default_connectors_map
      else None
    )

  if params.jdbc_jar_name is None or params.driver_curl_source.endswith("/None"):
    raise Fail(
      f"{params.db_flavor} JDBC driver cannot be downloaded from "
      f"{params.jdk_location}. Run 'ambari-server setup "
      f"--jdbc-db={params.db_flavor} --jdbc-driver={path_to_jdbc}' on the "
      "Ambari Server host."
    )

  if params.previous_jdbc_jar and os.path.isfile(params.previous_jdbc_jar):
    if params.previous_jdbc_jar_name != params.jdbc_jar_name:
      File(params.previous_jdbc_jar, action="delete")

  driver_curl_target = format("{params.kms_lib_path}/{jdbc_jar_name}")

  File(
    params.downloaded_custom_connector,
    content=DownloadSource(params.driver_curl_source),
    mode=0o644,
  )

  Directory(params.kms_lib_path, mode=0o755)

  if params.db_flavor.lower() == "sqla":
    Execute(
      ("tar", "-xvf", params.downloaded_custom_connector, "-C", params.tmp_dir),
      sudo=True,
      timeout=120,
      timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
    )

    Execute(
      (
        "cp",
        "--remove-destination",
        params.jar_path_in_archive,
        os.path.join(params.kms_lib_path, params.jdbc_jar_name),
      ),
      path=["/bin", "/usr/bin/"],
      sudo=True,
      timeout=60,
      timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
    )

    Directory(params.jdbc_libs_dir, cd_access="a", create_parents=True)

    native_libraries = sorted(glob.glob(params.libs_path_in_archive))
    if not native_libraries:
      raise Fail("SQL Anywhere native libraries were not found in the archive")
    for native_library in native_libraries:
      Execute(
        ("cp", "--remove-destination", native_library, params.jdbc_libs_dir),
        path=["/bin", "/usr/bin/"],
        sudo=True,
        timeout=60,
        timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
      )

    File(os.path.join(params.kms_lib_path, "sajdbc4.jar"), mode=0o644)
  else:
    Execute(
      (
        "cp",
        "--remove-destination",
        params.downloaded_custom_connector,
        os.path.join(params.kms_lib_path, params.jdbc_jar_name),
      ),
      path=["/bin", "/usr/bin/"],
      sudo=True,
      timeout=60,
      timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
    )

    File(os.path.join(params.kms_lib_path, params.jdbc_jar_name), mode=0o644)

  ModifyPropertiesFile(
    format("{kms_home}/install.properties"),
    properties=params.config["configurations"]["kms-properties"],
    owner=params.kms_user,
  )

  if params.db_flavor.lower() == "sqla":
    ModifyPropertiesFile(
      format("{kms_home}/install.properties"),
      properties={"SQL_CONNECTOR_JAR": format("{params.kms_lib_path}/sajdbc4.jar")},
      owner=params.kms_user,
    )
  else:
    ModifyPropertiesFile(
      format("{kms_home}/install.properties"),
      properties={"SQL_CONNECTOR_JAR": format("{driver_curl_target}")},
      owner=params.kms_user,
    )

  File(
    os.path.join(kms_home, "install.properties"),
    owner=params.kms_user,
    group=params.kms_group,
    mode=0o600,
  )


def enable_kms_plugin():
  import params

  if params.has_ranger_admin:
    password_validation(
      params.repo_config_password, "Ranger KMS repository config"
    )
    ranger_flag = False

    if params.stack_supports_ranger_kerberos and params.security_enabled:
      if not is_empty(params.rangerkms_principal) and params.rangerkms_principal != "":
        ranger_flag = check_ranger_service_support_kerberos(
          params.kms_user, params.rangerkms_keytab, params.rangerkms_principal
        )
      else:
        ranger_flag = check_ranger_service_support_kerberos(
          params.kms_user, params.spengo_keytab, params.spnego_principal
        )
    else:
      ranger_flag = check_ranger_service()

    if not ranger_flag:
      raise Fail("Could not get or create the Ranger KMS policy service")

    current_datetime = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    File(
      format("{kms_conf_dir}/ranger-security.xml"),
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
      content=format("<ranger>\n<enabled>{current_datetime}</enabled>\n</ranger>"),
    )

    Directory(
      [
        os.path.join("/etc", "ranger", params.repo_name),
        os.path.join("/etc", "ranger", params.repo_name, "policycache"),
      ],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o750,
      create_parents=True,
    )

    File(
      os.path.join(
        "/etc",
        "ranger",
        params.repo_name,
        "policycache",
        format("kms_{repo_name}.json"),
      ),
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    # remove plain-text password from xml configs
    plugin_audit_properties_copy = {}
    plugin_audit_properties_copy.update(
      params.config["configurations"]["ranger-kms-audit"]
    )

    if params.plugin_audit_password_property in plugin_audit_properties_copy:
      plugin_audit_properties_copy[params.plugin_audit_password_property] = "crypted"

    XmlConfig(
      "ranger-kms-audit.xml",
      conf_dir=params.kms_conf_dir,
      configurations=plugin_audit_properties_copy,
      configuration_attributes=params.config["configurationAttributes"][
        "ranger-kms-audit"
      ],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    XmlConfig(
      "ranger-kms-security.xml",
      conf_dir=params.kms_conf_dir,
      configurations=params.config["configurations"]["ranger-kms-security"],
      configuration_attributes=params.config["configurationAttributes"][
        "ranger-kms-security"
      ],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    # remove plain-text password from xml configs
    ranger_kms_policymgr_ssl_copy = {}
    ranger_kms_policymgr_ssl_copy.update(
      params.config["configurations"]["ranger-kms-policymgr-ssl"]
    )

    for prop in params.kms_plugin_password_properties:
      if prop in ranger_kms_policymgr_ssl_copy:
        ranger_kms_policymgr_ssl_copy[prop] = "crypted"

    XmlConfig(
      "ranger-policymgr-ssl.xml",
      conf_dir=params.kms_conf_dir,
      configurations=ranger_kms_policymgr_ssl_copy,
      configuration_attributes=params.config["configurationAttributes"][
        "ranger-kms-policymgr-ssl"
      ],
      owner=params.kms_user,
      group=params.kms_group,
      mode=0o640,
    )

    setup_ranger_plugin_keystore(
      params.xa_audit_db_is_enabled,
      params.credential_file,
      params.xa_audit_db_password,
      params.ssl_truststore_password,
      params.ssl_keystore_password,
      params.kms_user,
      params.kms_group,
      params.ambari_java_home,
      cred_lib_path_override=params.cred_lib_path,
    )

    # create ranger kms audit directory
    if (
      params.xa_audit_hdfs_is_enabled
      and params.has_namenode
      and params.has_hdfs_client_on_node
    ):
      try:
        params.HdfsResource(
          "/ranger/audit",
          type="directory",
          action="create_on_execute",
          owner=params.hdfs_user,
          group=params.hdfs_user,
          mode=0o755,
          recursive_chmod=True,
        )
        params.HdfsResource(
          "/ranger/audit/kms",
          type="directory",
          action="create_on_execute",
          owner=params.kms_user,
          group=params.kms_group,
          mode=0o750,
          recursive_chmod=True,
        )
        params.HdfsResource(None, action="execute")
      except Exception as err:
        Logger.exception(
          f"Audit directory creation in HDFS for RANGER KMS Ranger plugin failed with error:\n{err}"
        )
        raise Fail("Could not create Ranger KMS HDFS audit directories") from err

    if params.xa_audit_hdfs_is_enabled and len(params.namenode_host) > 1:
      Logger.info(
        "Audit to Hdfs enabled in NameNode HA environment, creating hdfs-site.xml"
      )
      XmlConfig(
        "hdfs-site.xml",
        conf_dir=params.kms_conf_dir,
        configurations=params.config["configurations"]["hdfs-site"],
        configuration_attributes=params.config["configurationAttributes"]["hdfs-site"],
        owner=params.kms_user,
        group=params.kms_group,
        mode=0o640,
      )
    else:
      File(format("{kms_conf_dir}/hdfs-site.xml"), action="delete")


def setup_kms_jce():
  import params

  if params.jce_name is not None:
    Directory(params.jce_source_dir, create_parents=True)

    jce_target = format("{jce_source_dir}/{jce_name}")

    File(
      jce_target,
      content=DownloadSource(format("{jdk_location}/{jce_name}")),
      mode=0o644,
    )

    File(
      [
        format("{java_home}/jre/lib/security/local_policy.jar"),
        format("{java_home}/jre/lib/security/US_export_policy.jar"),
      ],
      action="delete",
    )

    unzip_cmd = (
      "unzip",
      "-o",
      "-j",
      "-q",
      jce_target,
      "-d",
      format("{java_home}/jre/lib/security"),
    )

    Execute(
      unzip_cmd,
      only_if=lambda: os.path.isdir(
        os.path.join(params.java_home, "jre", "lib", "security")
      )
      and os.path.isfile(jce_target),
      path=["/bin/", "/usr/bin"],
      sudo=True,
      timeout=120,
      timeout_kill_strategy=TerminateStrategy.KILL_PROCESS_GROUP,
    )
  else:
    Logger.warning("Required jce policy zip is not available, need to setup manually")


def check_ranger_service():
  import params

  policymgr_mgr_url = validate_ranger_url(params.policymgr_mgr_url)
  ranger_adm_obj = Rangeradmin(url=policymgr_mgr_url)
  ambari_username_password_for_ranger = format(
    "{ambari_ranger_admin}:{ambari_ranger_password}"
  )
  identity = RangerAdminClient(policymgr_mgr_url).profile(
    params.admin_uname, params.admin_password
  )
  if identity is None:
    raise Fail("Configured Ranger Admin credentials do not authenticate")

  if identity is not None:
    user_resp_code = ranger_adm_obj.create_ambari_admin_user(
      params.ambari_ranger_admin,
      params.ambari_ranger_password,
      params.admin_uname_password,
    )
    if user_resp_code is not None and user_resp_code == 200:
      get_repo_flag = get_repo(
        policymgr_mgr_url, params.repo_name, ambari_username_password_for_ranger
      )
      if not get_repo_flag:
        return create_repo(
          policymgr_mgr_url,
          json.dumps(params.kms_ranger_plugin_repo),
          ambari_username_password_for_ranger,
        )
      else:
        return True
    else:
      return False
  else:
    Logger.error("Ranger service is not reachable")
    return False


@safe_retry(
  times=5, sleep_time=8, backoff_factor=1.5, err_class=Fail, return_on_fail=False
)
def create_repo(url, data, usernamepassword):
  try:
    base_url = ranger_service_api_url(url)
    base64string = (
      base64.b64encode(usernamepassword.encode()).decode().replace("\n", "")
    )
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    request = urllib.request.Request(base_url, data.encode(), headers)
    request.add_header("Authorization", f"Basic {base64string}")
    result = urllib.request.urlopen(request, timeout=20)
    try:
      response_code = result.getcode()
      result.read()
    finally:
      result.close()
    if response_code == 200:
      Logger.info("Repository created Successfully")
      return True
    else:
      Logger.info("Repository not created")
      return False
  except urllib.error.URLError as e:
    if isinstance(e, urllib.error.HTTPError):
      raise Fail(f"Error creating service. Http status code - {e.code}.")
    else:
      raise Fail(f"Error creating service. Reason - {e.reason}.")
  except socket.timeout as e:
    raise Fail(f"Error creating service. Reason - {e}")


@safe_retry(
  times=5, sleep_time=8, backoff_factor=1.5, err_class=Fail, return_on_fail=False
)
def get_repo(url, name, usernamepassword):
  try:
    base_url = ranger_service_api_url(
      url,
      serviceName=name,
      serviceType="kms",
      isEnabled="true",
    )
    request = urllib.request.Request(base_url)
    base64string = (
      base64.b64encode(usernamepassword.encode()).decode().replace("\n", "")
    )
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    request.add_header("Authorization", f"Basic {base64string}")
    result = urllib.request.urlopen(request, timeout=20)
    try:
      response_code = result.getcode()
      response_body = result.read()
    finally:
      result.close()

    try:
      response = json.loads(response_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
      raise Fail("Ranger returned an invalid repository response") from err

    if response_code == 200 and isinstance(response, list) and isinstance(name, str):
      expected_name = name.casefold()
      for repo in response:
        if not isinstance(repo, dict):
          continue
        repo_name = repo.get("name")
        if isinstance(repo_name, str) and repo_name.casefold() == expected_name:
          Logger.info("KMS repository exists")
          return True

    Logger.info("KMS repository does not exist")
    return False
  except urllib.error.URLError as e:
    if isinstance(e, urllib.error.HTTPError):
      raise Fail(
        f"Error getting {name} service. Http status code - {e.code}."
      )
    else:
      raise Fail(f"Error getting {name} service. Reason - {e.reason}.")
  except socket.timeout as e:
    raise Fail(f"Error getting {name} service. Reason - {e}")


def check_ranger_service_support_kerberos(user, keytab, principal):
  import params

  policymgr_mgr_url = validate_ranger_url(params.policymgr_mgr_url)
  ranger_adm_obj = RangeradminV2(url=policymgr_mgr_url)
  response_code = ranger_adm_obj.check_ranger_login_curl(
    user, keytab, principal, policymgr_mgr_url, True
  )

  if response_code is not None and response_code[0] == 200:
    get_repo_name_response = ranger_adm_obj.get_repository_by_name_curl(
      user, keytab, principal, params.repo_name, "kms", "true", is_keyadmin=True
    )
    if get_repo_name_response is not None:
      Logger.info(f"KMS repository {get_repo_name_response['name']} exist")
      return True
    else:
      create_repo_response = ranger_adm_obj.create_repository_curl(
        user,
        keytab,
        principal,
        params.repo_name,
        json.dumps(params.kms_ranger_plugin_repo),
        None,
        is_keyadmin=True,
      )
      if create_repo_response is not None and len(create_repo_response) > 0:
        return True
      else:
        return False
  else:
    Logger.error("Ranger service is not reachable")
    return False


def update_password_configs():
  import params

  ModifyPropertiesFile(
    format("{kms_home}/install.properties"),
    properties={
      "db_root_password": "_",
      "db_password": "_",
      "KMS_MASTER_KEY_PASSWD": "_",
      "REPOSITORY_CONFIG_PASSWORD": "_",
    },
    owner=params.kms_user,
  )
